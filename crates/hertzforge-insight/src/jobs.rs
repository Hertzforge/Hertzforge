//! The job engine (stated in three sentences there): ONE job at a
//! time; records are built OFF-lock and the session mutex is taken only at
//! commit; job status lives OUTSIDE the session in its own mutex. Progress
//! flows through a callback the tauri layer adapts onto `tauri::Emitter`
//! (`device_status.rs` precedent); bulk data never rides progress. Cancel is
//! a shared AtomicBool checked at record boundaries. Locks recover from
//! poisoning.

use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;

/// The size policy.
pub const PROMPT_ABOVE_BYTES: u64 = 1 << 30; // 1 GiB
pub const REFUSE_ABOVE_BYTES: u64 = 4 << 30; // 4 GiB

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum JobPhase {
    Idle,
    Running,
    Cancelling,
    Done,
    Failed,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JobStatus {
    pub id: u64,
    pub phase: JobPhase,
    pub label: String,
    pub records_done: usize,
    pub bytes_done: u64,
    pub bytes_total: u64,
    pub error: Option<String>,
}

impl Default for JobStatus {
    fn default() -> Self {
        JobStatus {
            id: 0,
            phase: JobPhase::Idle,
            label: String::new(),
            records_done: 0,
            bytes_done: 0,
            bytes_total: 0,
            error: None,
        }
    }
}

/// Recover a poisoned lock: the data under these locks
/// is status/session state whose invariants are re-validated on use; refusing
/// forever because a worker panicked once is worse than recovering.
pub fn lock_recover<'a, T>(m: &'a Mutex<T>) -> std::sync::MutexGuard<'a, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

pub struct JobEngine {
    status: Arc<Mutex<JobStatus>>,
    cancel: Arc<AtomicBool>,
    handle: Mutex<Option<JoinHandle<()>>>,
    next_id: Mutex<u64>,
    /// The worker's stack size; None takes the platform's default. A test
    /// asks for one no system can give, to make the spawn fail.
    stack_size: Option<usize>,
}

impl Default for JobEngine {
    fn default() -> Self {
        JobEngine {
            status: Arc::new(Mutex::new(JobStatus::default())),
            cancel: Arc::new(AtomicBool::new(false)),
            handle: Mutex::new(None),
            next_id: Mutex::new(0),
            stack_size: None,
        }
    }
}

impl JobEngine {
    pub fn status(&self) -> JobStatus {
        lock_recover(&self.status).clone()
    }

    pub fn cancel(&self) {
        let mut st = lock_recover(&self.status);
        if st.phase == JobPhase::Running {
            st.phase = JobPhase::Cancelling;
            self.cancel.store(true, Ordering::SeqCst);
        }
    }

    /// Start a job unless one is running. `work` receives (progress, cancel)
    /// and returns Ok(records_done) or Err(message). `on_change` fires on
    /// every status transition and throttled progress (the Emitter adapter).
    pub fn start<W, C>(&self, label: &str, work: W, on_change: C) -> Result<u64, StartError>
    where
        W: FnOnce(&mut dyn FnMut(usize, u64, u64), &dyn Fn() -> bool) -> Result<usize, String>
            + Send
            + 'static,
        C: Fn(JobStatus) + Send + Sync + 'static,
    {
        {
            let st = lock_recover(&self.status);
            if matches!(st.phase, JobPhase::Running | JobPhase::Cancelling) {
                return Err(StartError::Busy);
            }
        }
        // Reap the previous worker so handles never accumulate.
        if let Some(h) = lock_recover(&self.handle).take() {
            let _ = h.join();
        }
        let id = {
            let mut n = lock_recover(&self.next_id);
            *n += 1;
            *n
        };
        self.cancel.store(false, Ordering::SeqCst);
        {
            let mut st = lock_recover(&self.status);
            *st = JobStatus {
                id,
                phase: JobPhase::Running,
                label: label.into(),
                ..JobStatus::default()
            };
            on_change(st.clone());
        }
        let status = Arc::clone(&self.status);
        let cancel = Arc::clone(&self.cancel);
        let on_change = Arc::new(on_change);
        let oc = Arc::clone(&on_change);
        let mut builder = std::thread::Builder::new().name(format!("insight-job-{id}"));
        if let Some(size) = self.stack_size {
            builder = builder.stack_size(size);
        }
        let spawned = builder.spawn(move || {
            let mut last_emit = std::time::Instant::now();
            let mut progress = |records: usize, done: u64, total: u64| {
                let mut st = lock_recover(&status);
                st.records_done = records;
                st.bytes_done = done;
                st.bytes_total = total;
                // Throttle progress emissions to ~10 Hz.
                if last_emit.elapsed().as_millis() >= 100 {
                    last_emit = std::time::Instant::now();
                    oc(st.clone());
                }
            };
            let cancelled = || cancel.load(Ordering::SeqCst);
            let result = work(&mut progress, &cancelled);
            let mut st = lock_recover(&status);
            match result {
                Ok(n) => {
                    st.records_done = n;
                    st.phase = if cancel.load(Ordering::SeqCst) {
                        JobPhase::Failed
                    } else {
                        JobPhase::Done
                    };
                    if st.phase == JobPhase::Failed {
                        st.error = Some("cancelled".into());
                    }
                }
                Err(e) => {
                    st.phase = JobPhase::Failed;
                    st.error = Some(e);
                }
            }
            oc(st.clone());
        });
        // A job that never started has failed; leaving it Running would
        // refuse every later job as busy.
        let handle = match spawned {
            Ok(handle) => handle,
            Err(e) => {
                let err = StartError::Spawn(e.to_string());
                let mut st = lock_recover(&self.status);
                st.phase = JobPhase::Failed;
                st.error = Some(err.to_string());
                on_change(st.clone());
                return Err(err);
            }
        };
        *lock_recover(&self.handle) = Some(handle);
        Ok(id)
    }

    /// Test/shutdown helper: wait for the current worker.
    pub fn join(&self) {
        if let Some(h) = lock_recover(&self.handle).take() {
            let _ = h.join();
        }
    }
}

/// Why a job did not start.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StartError {
    /// Another job is running or cancelling.
    Busy,
    /// The worker thread could not be started; the system's reason.
    Spawn(String),
}

impl std::fmt::Display for StartError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            StartError::Busy => write!(f, "another job is already running"),
            StartError::Spawn(e) => write!(f, "the job's worker thread could not be started: {e}"),
        }
    }
}

impl std::error::Error for StartError {}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    #[test]
    fn single_job_policy_and_lifecycle() {
        let engine = JobEngine::default();
        let emissions = Arc::new(AtomicUsize::new(0));
        let e2 = Arc::clone(&emissions);
        let id = engine
            .start(
                "import",
                move |progress, _cancel| {
                    for i in 0..5 {
                        progress(i, i as u64 * 100, 500);
                        std::thread::sleep(std::time::Duration::from_millis(5));
                    }
                    Ok(5)
                },
                move |_st| {
                    e2.fetch_add(1, Ordering::SeqCst);
                },
            )
            .unwrap();
        assert!(id > 0);
        // Second start while running -> Busy.
        let busy = engine.start("again", |_, _| Ok(0), |_| {});
        assert_eq!(busy, Err(StartError::Busy));
        engine.join();
        let st = engine.status();
        assert_eq!(st.phase, JobPhase::Done);
        assert_eq!(st.records_done, 5);
        assert!(
            emissions.load(Ordering::SeqCst) >= 2,
            "start + terminal at minimum"
        );
        // After completion a new job starts fine.
        engine.start("next", |_, _| Ok(0), |_| {}).unwrap();
        engine.join();
    }

    #[test]
    fn cancel_reaches_the_worker_and_marks_failed() {
        let engine = JobEngine::default();
        engine
            .start(
                "long",
                |progress, cancel| {
                    for i in 0..1000 {
                        if cancel() {
                            return Ok(i);
                        }
                        progress(i, i as u64, 1000);
                        std::thread::sleep(std::time::Duration::from_millis(2));
                    }
                    Ok(1000)
                },
                |_| {},
            )
            .unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        engine.cancel();
        engine.join();
        let st = engine.status();
        assert_eq!(st.phase, JobPhase::Failed);
        assert_eq!(st.error.as_deref(), Some("cancelled"));
        assert!(st.records_done < 1000);
    }

    #[test]
    fn worker_error_reports_failed_with_message() {
        let engine = JobEngine::default();
        engine
            .start("bad", |_, _| Err("boom at byte 42".into()), |_| {})
            .unwrap();
        engine.join();
        let st = engine.status();
        assert_eq!(st.phase, JobPhase::Failed);
        assert!(st.error.as_deref().unwrap().contains("boom"));
    }

    /// A worker thread that cannot be started is reported as that, with the
    /// system's reason, not as a busy engine, and does not leave the engine
    /// refusing the next job.
    #[test]
    fn failed_spawn_is_not_reported_as_busy() {
        let mut engine = JobEngine {
            stack_size: Some(1 << 60),
            ..JobEngine::default()
        };
        let err = engine
            .start("import", |_, _| Ok(0), |_| {})
            .expect_err("a 1 EiB stack cannot be had");
        assert!(matches!(err, StartError::Spawn(_)), "{err:?}");
        assert!(err.to_string().contains("could not be started"), "{err}");
        let st = engine.status();
        assert_eq!(st.phase, JobPhase::Failed);
        assert_eq!(st.error, Some(err.to_string()));
        engine.stack_size = None;
        engine.start("next", |_, _| Ok(0), |_| {}).unwrap();
        engine.join();
    }
}
