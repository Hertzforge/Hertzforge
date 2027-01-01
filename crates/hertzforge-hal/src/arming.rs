//! What an arm is waiting on, told to whoever watches it.
//!
//! An arm on gauges takes many seconds: the DT9837A checks every sensor for an open or
//! a shorted cable, and every backend waits for the IEPE inputs to settle
//! ([`crate::iepe_settle`]). [`watched`] runs the arm and hands on each step the code
//! under it names with [`tell`]. The watcher belongs to the thread that arms, so two
//! stations in one process never hear each other, and a backend needs no handle to it.
//!
//! It reports and decides nothing: an arm runs the same, watched or not.

use std::cell::RefCell;
use std::rc::Rc;

/// A step of the arm.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ArmStep {
    /// Looking for open and shorted sensor cables.
    Checking,
    /// Waiting for the sensors' offsets to stop moving.
    Settling,
}

type Watcher = Rc<dyn Fn(ArmStep)>;

thread_local! {
    static WATCHER: RefCell<Option<Watcher>> = const { RefCell::new(None) };
}

/// Puts back the watcher that was there, also when the arm panics.
struct PutBack(Option<Watcher>);

impl Drop for PutBack {
    fn drop(&mut self) {
        let before = self.0.take();
        WATCHER.with(|w| *w.borrow_mut() = before);
    }
}

/// Run `arm` with `on` hearing every step told on this thread meanwhile.
pub fn watched<R>(on: impl Fn(ArmStep) + 'static, arm: impl FnOnce() -> R) -> R {
    let _put_back = PutBack(WATCHER.with(|w| w.borrow_mut().replace(Rc::new(on))));
    arm()
}

/// The arm on this thread has come to `step`. Nothing happens when nobody watches.
pub fn tell(step: ArmStep) {
    let watcher = WATCHER.with(|w| w.borrow().clone());
    if let Some(on) = watcher {
        on(step);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::iepe_settle::{IepeSettle, SettleChannel};

    fn channel() -> SettleChannel {
        SettleChannel {
            physical: "0".into(),
            table_index: Some(1),
            column: 0,
            range_v: 10.0,
        }
    }

    /// The settle names itself, so every backend that runs it is heard without a line
    /// of its own; a settle with no sensor to wait for says nothing.
    #[test]
    fn a_settle_is_heard_while_it_is_watched_and_only_then() {
        let heard = Rc::new(RefCell::new(Vec::new()));
        let to = heard.clone();
        watched(
            move |s| to.borrow_mut().push(s),
            || {
                IepeSettle::new(Vec::new(), 1, 8192.0);
                assert!(WATCHER.with(|w| w.borrow().is_some()));
                IepeSettle::new(vec![channel()], 1, 8192.0);
            },
        );
        IepeSettle::new(vec![channel()], 1, 8192.0);
        assert_eq!(*heard.borrow(), [ArmStep::Settling]);
    }
}
