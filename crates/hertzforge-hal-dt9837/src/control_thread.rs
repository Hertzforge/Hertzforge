//! The class of the threads that keep a run going, on macOS and Windows.
//!
//! The loop reads a block every 20 ms or so and sleeps a millisecond at a time until it is
//! there, and each look at the module is made on the driver's thread ([`crate::watched`]).
//! macOS wakes an ordinary thread late while other programs start, by 10 ms and more each
//! time, and one block takes a dozen wake-ups. Three runs of Random on a DT9837A ended that
//! way, after 29, 47 and 42 minutes, the last with 151 ms between two blocks and nothing wrong
//! in what was measured or played.
//!
//! So these threads run in the real-time class, the one audio programs use. With programs
//! starting all the time, a thread in it was never woken more than 0.1 ms late in 17 s, and an
//! ordinary one was 4 ms late or more 150 times. `QOS_CLASS_USER_INTERACTIVE` made no
//! difference: macOS accepts it and leaves a program with no window at its ordinary priority.
//!
//! The driver library receives every sample through two threads of its own, and a run ended with
//! no samples for 81 ms while the loop kept its beat. They get the class too
//! ([`raise_started_by`]).
//!
//! On Windows the class is the multimedia scheduler's "Pro Audio", the one the NI station's
//! control thread runs in and for the reason measured there. The SDK's own threads are left as
//! they are.
//!
//! Nothing is asked for on Linux: it has not been measured there. The class ends with the
//! thread.

/// Ask for the class for the calling thread, once. `false` when the system refused.
#[cfg(target_os = "macos")]
pub(crate) fn raise() -> bool {
    use std::cell::Cell;
    thread_local!(static ASKED: Cell<Option<bool>> = const { Cell::new(None) });
    ASKED.with(|asked| {
        asked.get().unwrap_or_else(|| {
            let raised = mach::set_real_time(mach::this_thread());
            asked.set(Some(raised));
            raised
        })
    })
}

/// Ask for the class for the calling thread, once. `false` when the system refused.
#[cfg(windows)]
pub(crate) fn raise() -> bool {
    use std::cell::OnceCell;
    thread_local!(static CLASS: OnceCell<Option<pro_audio::Registration>> = const { OnceCell::new() });
    CLASS.with(|c| c.get_or_init(pro_audio::Registration::new).is_some())
}

#[cfg(not(any(target_os = "macos", windows)))]
pub(crate) fn raise() -> bool {
    true
}

#[cfg(windows)]
mod pro_audio {
    use windows_sys::Win32::Foundation::HANDLE;
    use windows_sys::Win32::System::Threading::{
        AvRevertMmThreadCharacteristics, AvSetMmThreadCharacteristicsW,
    };

    /// The calling thread's registration, given back when the thread ends. The handle is a raw
    /// pointer, so this cannot leave the thread that made it, the only one that may give it back.
    pub(super) struct Registration(HANDLE);

    impl Registration {
        pub(super) fn new() -> Option<Self> {
            let name: Vec<u16> = "Pro Audio\0".encode_utf16().collect();
            let mut task = 0u32;
            // SAFETY: `name` ends in a NUL and outlives the call; `task` is a valid out-pointer.
            let h = unsafe { AvSetMmThreadCharacteristicsW(name.as_ptr(), &mut task) };
            (!h.is_null()).then_some(Self(h))
        }
    }

    impl Drop for Registration {
        fn drop(&mut self) {
            // SAFETY: the handle came from this thread's registration and is given back once.
            unsafe { AvRevertMmThreadCharacteristics(self.0) };
        }
    }
}

/// Do what opens the module, and give the class to the library's threads: those `open` starts,
/// which have no name, and the USB library's, which may be there already.
#[cfg(target_os = "macos")]
pub(crate) fn raise_started_by<T>(open: impl FnOnce() -> T) -> T {
    let before = mach::Threads::now();
    let opened = open();
    let after = mach::Threads::now();
    for &t in after.ports() {
        let started = !before.ports().contains(&t);
        match mach::name_of(t).as_deref() {
            Some(USB_THREAD) => {}
            Some("") if started => {}
            _ => continue,
        }
        // Refused, the reading thread is too, and says so.
        let _ = mach::set_real_time(t);
    }
    opened
}

#[cfg(not(any(target_os = "macos", windows)))]
pub(crate) fn raise_started_by<T>(open: impl FnOnce() -> T) -> T {
    open()
}

/// The thread on which libusb hears from macOS that a transfer is done.
#[cfg(target_os = "macos")]
const USB_THREAD: &str = "org.libusb.device-hotplug";

/// Whether the calling thread has the class (tests).
#[cfg(all(test, target_os = "macos"))]
pub(crate) fn raised() -> bool {
    mach::is_real_time()
}

#[cfg(target_os = "macos")]
mod mach {
    use std::ffi::{c_char, c_void, CStr};

    /// How often the thread has work, how much at a time, and how soon it must be done, in ms.
    /// It takes more when it needs more; another real-time thread may then go first.
    const PERIOD_MS: f64 = 20.0;
    const WORK_MS: f64 = 5.0;
    const WITHIN_MS: f64 = 10.0;

    /// `THREAD_TIME_CONSTRAINT_POLICY` and its size in words, `<mach/thread_policy.h>`.
    const TIME_CONSTRAINT: u32 = 2;
    const WORDS: u32 = 4;

    /// `thread_time_constraint_policy_data_t`, in ticks of the machine's clock.
    #[repr(C)]
    #[derive(Default)]
    struct TimeConstraint {
        period: u32,
        computation: u32,
        constraint: u32,
        preemptible: i32,
    }

    #[repr(C)]
    struct Timebase {
        numer: u32,
        denom: u32,
    }

    extern "C" {
        fn pthread_self() -> *mut c_void;
        fn pthread_mach_thread_np(thread: *mut c_void) -> u32;
        fn pthread_from_mach_thread_np(thread: u32) -> *mut c_void;
        fn pthread_getname_np(thread: *mut c_void, name: *mut c_char, len: usize) -> i32;
        static mach_task_self_: u32;
        fn task_threads(task: u32, threads: *mut *mut u32, count: *mut u32) -> i32;
        fn mach_port_deallocate(task: u32, name: u32) -> i32;
        fn vm_deallocate(task: u32, address: usize, size: usize) -> i32;
        fn mach_timebase_info(info: *mut Timebase) -> i32;
        fn thread_policy_set(
            thread: u32,
            flavor: u32,
            policy: *const TimeConstraint,
            words: u32,
        ) -> i32;
        #[cfg(test)]
        fn thread_policy_get(
            thread: u32,
            flavor: u32,
            policy: *mut TimeConstraint,
            words: *mut u32,
            get_default: *mut i32,
        ) -> i32;
    }

    pub(super) fn this_thread() -> u32 {
        // SAFETY: both take and give plain handles of the calling thread.
        unsafe { pthread_mach_thread_np(pthread_self()) }
    }

    /// The process's threads at one moment. Each is held by a right that ends with this.
    pub(super) struct Threads {
        list: *mut u32,
        count: u32,
    }

    impl Threads {
        pub(super) fn now() -> Self {
            let (mut list, mut count) = (std::ptr::null_mut(), 0);
            // SAFETY: it fills in the two, or leaves them as they are when it fails.
            let got = unsafe { task_threads(mach_task_self_, &mut list, &mut count) };
            if got != 0 || list.is_null() {
                (list, count) = (std::ptr::null_mut(), 0);
            }
            Threads { list, count }
        }

        pub(super) fn ports(&self) -> &[u32] {
            if self.list.is_null() {
                return &[];
            }
            // SAFETY: the kernel gave `count` words at `list`, ours until `drop`.
            unsafe { std::slice::from_raw_parts(self.list, self.count as usize) }
        }
    }

    impl Drop for Threads {
        fn drop(&mut self) {
            if self.list.is_null() {
                return;
            }
            // SAFETY: the rights and the memory came from `task_threads` and end here once.
            unsafe {
                for &t in self.ports() {
                    mach_port_deallocate(mach_task_self_, t);
                }
                let size = self.count as usize * std::mem::size_of::<u32>();
                vm_deallocate(mach_task_self_, self.list as usize, size);
            }
        }
    }

    /// A thread's name, empty when it has none; `None` when it has ended.
    pub(super) fn name_of(thread: u32) -> Option<String> {
        let mut name = [0 as c_char; 64];
        // SAFETY: a null handle is turned away; the name is at most as long as the buffer.
        unsafe {
            let t = pthread_from_mach_thread_np(thread);
            if t.is_null() || pthread_getname_np(t, name.as_mut_ptr(), name.len()) != 0 {
                return None;
            }
            Some(CStr::from_ptr(name.as_ptr()).to_string_lossy().into_owned())
        }
    }

    pub(super) fn set_real_time(thread: u32) -> bool {
        let mut t = Timebase { numer: 0, denom: 0 };
        // SAFETY: it fills in the struct it is given.
        if unsafe { mach_timebase_info(&mut t) } != 0 || t.numer == 0 {
            return false;
        }
        let ticks = |ms: f64| (ms * 1e6 * f64::from(t.denom) / f64::from(t.numer)) as u32;
        let policy = TimeConstraint {
            period: ticks(PERIOD_MS),
            computation: ticks(WORK_MS),
            constraint: ticks(WITHIN_MS),
            preemptible: 1,
        };
        // SAFETY: it reads the struct, `WORDS` long, and acts on that thread alone.
        unsafe { thread_policy_set(thread, TIME_CONSTRAINT, &policy, WORDS) == 0 }
    }

    #[cfg(test)]
    pub(super) fn is_real_time() -> bool {
        let (mut policy, mut words, mut default) = (TimeConstraint::default(), WORDS, 0);
        // SAFETY: it fills in the struct, `WORDS` long, and reads the calling thread alone.
        let me = this_thread();
        let got = unsafe {
            thread_policy_get(me, TIME_CONSTRAINT, &mut policy, &mut words, &mut default)
        };
        // `default` comes back set when the thread has no such policy of its own.
        got == 0 && default == 0 && policy.period > 0
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::*;
    use std::sync::mpsc::{channel, Sender};
    use std::thread::{Builder, JoinHandle};

    /// A thread that says, when asked, whether it has the class.
    fn thread(name: Option<&str>) -> (Sender<()>, JoinHandle<bool>) {
        let (ask, asked) = channel();
        let (up, is_up) = channel();
        let named = name.map_or(Builder::new(), |n| Builder::new().name(n.into()));
        let t = named.spawn(move || {
            up.send(()).unwrap();
            asked.recv().unwrap();
            raised()
        });
        is_up.recv().unwrap();
        (ask, t.unwrap())
    }

    /// The library's threads get the class, and no other thread of the program does.
    #[test]
    fn the_librarys_threads_are_woken_on_time() {
        let usb = thread(Some(USB_THREAD));
        let there = thread(Some("there-before"));
        let (started, named) = raise_started_by(|| (thread(None), thread(Some("another"))));
        let has = |(ask, t): (Sender<()>, JoinHandle<bool>)| {
            ask.send(()).unwrap();
            t.join().unwrap()
        };
        assert_eq!(
            (has(usb), has(started), has(there), has(named)),
            (true, true, false, false)
        );
    }
}
