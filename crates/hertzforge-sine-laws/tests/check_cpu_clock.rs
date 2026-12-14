//! The Sine check times a law's calls on the calling thread's CPU time, not
//! the wall clock: a law is charged for its own work, and not for the time the
//! host spent elsewhere while the check's thread waited (decided by Kevin,
//! 2026-12-04, after good laws failed the check on a busy host). The fixture
//! stands in for a busy host with a law whose every call waits 4 ms without
//! working, over the 2.5 ms budget on the wall clock; a law that works for its
//! time is still charged (`hertzforge-sine` `law` unit tests).
//!
//! The verdict is on the share of calls charged over budget, not on the
//! slowest call. Charged on the wall clock, every call here is over (each
//! waits 4 ms against 2.5 ms), so the run ends on a law fault and every call is
//! a miss. On a virtual machine, such as the hosted macOS runners, a thread's
//! CPU time can also count time the host took the CPU away, so one call in a
//! run may be charged a few ms though it worked for about 0.03 ms (7.665 ms and
//! 2.986 ms seen there); a test on the slowest call failed a correct clock.

mod common;

use common::station_for;
use hertzforge_sine::law::servo_blend::{ServoBlendFactory, ServoBlendParams};
use hertzforge_sine::law::{
    LawDescriptor, LawFault, LawValues, SineControlLaw, SineLawFactory, SineLawSetup, TickInputs,
    TickOutputs,
};
use hertzforge_sine_laws::{run_check_case, SineCaseEnd, SineCheckCase};
use std::sync::Arc;
use std::time::Duration;

/// The built-in law, with every call held 4 ms off the CPU first.
struct Waits(Box<dyn SineControlLaw + Send>);

impl SineControlLaw for Waits {
    fn name(&self) -> &str {
        self.0.name()
    }
    fn engage(
        &mut self,
        inputs: &TickInputs<'_>,
        values: &mut LawValues,
    ) -> Result<TickOutputs, LawFault> {
        std::thread::sleep(Duration::from_millis(4));
        self.0.engage(inputs, values)
    }
    fn tick(
        &mut self,
        inputs: &TickInputs<'_>,
        values: &mut LawValues,
    ) -> Result<TickOutputs, LawFault> {
        std::thread::sleep(Duration::from_millis(4));
        self.0.tick(inputs, values)
    }
    fn adjust(&mut self, key: &str, value: f64) -> Result<(), LawFault> {
        self.0.adjust(key, value)
    }
}

struct WaitsFactory(ServoBlendFactory);

impl SineLawFactory for WaitsFactory {
    fn build(&self, setup: &SineLawSetup<'_>) -> Result<Box<dyn SineControlLaw + Send>, LawFault> {
        Ok(Box::new(Waits(self.0.build(setup)?)))
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
}

#[test]
fn the_check_does_not_charge_a_law_for_time_its_thread_spent_off_the_cpu() {
    let f = Arc::new(WaitsFactory(ServoBlendFactory {
        params: ServoBlendParams::default(),
    }));
    let case = SineCheckCase::Delay;
    let m = run_check_case(case, f, station_for(case)).expect("the case runs");
    assert!(
        !matches!(m.end, SineCaseEnd::LawFault(_)),
        "the case ended on a law fault: {:?}",
        m.end
    );
    assert!(m.calls > 0, "the law was never called");
    // At most one call in ten over budget. Charged on the wall clock it is
    // every call.
    assert!(
        m.misses * 10 <= m.calls,
        "{} of {} calls that waited 4 ms were charged over their {:.2} ms budget \
         (slowest {:?} ms)",
        m.misses,
        m.calls,
        m.budget_ms,
        m.worst_call_ms
    );
}
