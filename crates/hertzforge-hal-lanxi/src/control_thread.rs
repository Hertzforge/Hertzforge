//! The class of the thread that drives, on macOS.
//!
//! The loop sleeps a millisecond at a time until a tick is due ([`crate::pace`]). macOS wakes
//! an ordinary thread late when other programs are busy, by 10 to 25 ms, and the engine takes
//! a tick that is half a block late for a loop that cannot keep up and stops the drive. On a
//! Mac with a game and a compiler running, 7 of 8 sine runs at 131,072 Hz ended that way.
//! With the thread in the class macOS gives to what a person is waiting on, none of 8 did,
//! run at the same time.
//!
//! Nothing is asked for on Windows or Linux: neither has been measured with this backend.
//! The class ends with the thread, which is the run's own.

/// Ask for the class for the calling thread, once. `false` when the system refused.
#[cfg(target_os = "macos")]
pub(crate) fn raise() -> bool {
    use std::cell::Cell;
    extern "C" {
        /// `<pthread/qos.h>`: 0 when the class is set.
        fn pthread_set_qos_class_self_np(class: u32, relative_priority: i32) -> i32;
    }
    thread_local!(static ASKED: Cell<Option<bool>> = const { Cell::new(None) });
    ASKED.with(|asked| {
        asked.get().unwrap_or_else(|| {
            // SAFETY: it takes two integers and acts on the calling thread alone.
            let raised = unsafe { pthread_set_qos_class_self_np(USER_INTERACTIVE, 0) } == 0;
            asked.set(Some(raised));
            raised
        })
    })
}

#[cfg(not(target_os = "macos"))]
pub(crate) fn raise() -> bool {
    true
}

/// `QOS_CLASS_USER_INTERACTIVE`.
#[cfg(target_os = "macos")]
const USER_INTERACTIVE: u32 = 0x21;

/// Whether the calling thread has the class (tests).
#[cfg(all(test, target_os = "macos"))]
pub(crate) fn raised() -> bool {
    extern "C" {
        /// `<sys/qos.h>`: the class the calling thread asked for.
        fn qos_class_self() -> u32;
    }
    // SAFETY: it takes nothing and reads the calling thread's class.
    unsafe { qos_class_self() == USER_INTERACTIVE }
}
