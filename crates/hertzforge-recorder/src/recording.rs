//! The recording writer and reader.
//!
//! [`RecordingWriter`] puts a recording onto the capture crate's [`CaptureSink`] (a
//! writer thread behind a bounded ring): it batches frames into chunks of about
//! 100 ms, keeps position-accurate gap records, and writes the recording's own record,
//! `stream.json`, provisionally (`complete: false`) before any frame reaches the
//! disk, so a recording cut short by a crash is still readable, and again when it
//! ends. `stream.json` is the run folder's description of a stream of kind
//! `recording` (`docs/run-folder.md`); it sits beside the writer's `capture.json`.
//!
//! [`RecordingReader`] opens a recording's folder, reads both records, recovers a
//! recording whose writer died before `capture.json` was written, and takes the frame
//! count from the size of `telemetry.f32`, never from a record. Region reads are
//! seeks: the reader never loads the whole file.

use std::io::{self, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use hertzforge_capture::{
    disk_budget_max_seconds, CaptureConfig, CaptureSidecar, CaptureSink, DurabilityConfig,
};
use hertzforge_channel_table::ChannelTable;
use serde::{Deserialize, Serialize};

use crate::acq::AcquisitionConfig;
use crate::trigger::TriggerEvent;

/// The recording's own record in its folder: the run folder's stream description.
pub const STREAM_FILE: &str = "stream.json";

/// The stream kind a recording is, in the run folder.
pub const RECORDING_KIND: &str = "recording";

/// The `t0_convention` value for trigger-relative time (t=0 at the trigger
/// sample; pre-trigger frames have negative time).
pub const T0_TRIGGER: &str = "trigger";

/// The `t0_convention` value for start-relative time (t=0 at the first frame).
pub const T0_START: &str = "start";

/// The ring depth (in ~100 ms chunks) handed to the capture sink: 512 chunks
/// at ~100 ms each absorbs a ~51 s disk stall before anything drops.
pub const DEFAULT_RING_CAPACITY: usize = 512;

/// A recorded ring drop: `dropped_frames` frames are MISSING from the file at
/// file-frame position `at_frame` (i.e. the frame that now sits at index
/// `at_frame` was recorded `dropped_frames` frames after the one at
/// `at_frame - 1`). Position-accurate gap accounting.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GapRecord {
    /// File-frame index where the dropped frames would have landed.
    pub at_frame: u64,
    /// Number of frames dropped at that position.
    pub dropped_frames: u64,
}

/// One recorded row as a stream names it: its table index, its unit and its words.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StreamChannel {
    pub index: u32,
    pub unit: String,
    #[serde(default)]
    pub description: String,
}

/// The recording's own record (`stream.json`), written alongside the writer's
/// `capture.json`: provisionally (`complete: false`) before any data, finalized when the
/// recording ends. It is the run folder's description of a stream of kind `recording`
/// (`docs/run-folder.md`), with the Recorder's own facts as further members; its fields
/// are PROTOCOL's ("Recorder Records"); a reader ignores fields it does not know.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RecorderSidecar {
    /// The stream's kind in the run folder: always `recording`.
    #[serde(default = "recording_kind")]
    pub kind: String,
    /// `false` until the recording is finalized. A recording found on disk with
    /// `complete: false` was cut short by a crash, and its file holds what reached
    /// the disk.
    #[serde(alias = "clean")]
    pub complete: bool,
    /// The recording's name, `rec_NNNN`.
    #[serde(default)]
    pub name: String,
    /// What began it: `start`, `manual` or `level`.
    #[serde(default)]
    pub trigger: String,
    /// The rate asked of the station, Hz.
    #[serde(default)]
    pub requested_fs_hz: f64,
    /// The rate the station programmed, Hz: the file is at this rate.
    #[serde(alias = "native_rate_hz")]
    pub fs_hz: f64,
    /// The station's stated input group delay, frames. None when it states none.
    #[serde(default)]
    pub group_delay_frames: Option<f64>,
    /// The recorded rows' `index`es, in column order.
    #[serde(default)]
    pub rows: Vec<u32>,
    /// The recorded rows' units, in column order.
    #[serde(default)]
    pub units: Vec<String>,
    /// The recorded rows in slot order, as the run folder names a stream's channels.
    #[serde(default)]
    pub channels: Vec<StreamChannel>,
    /// The station frame of the file's first frame.
    #[serde(default)]
    pub first_station_frame: u64,
    /// The station frame of the trigger, file frame `pre_frames`: t = 0.
    #[serde(alias = "trigger_frame_global", default)]
    pub trigger_station_frame: u64,
    /// The pre-window held at the start of the file.
    #[serde(alias = "pretrigger_frames")]
    pub pre_frames: u64,
    /// The pre-window asked; more than held when it had not filled.
    #[serde(default)]
    pub pre_frames_asked: u64,
    /// The frames written, as the writer counted them (0 until finalized).
    #[serde(default)]
    pub frames: u64,
    /// Position-accurate records of missing frames (empty when gap-free).
    pub gaps: Vec<GapRecord>,
    /// The marks inside the recording.
    #[serde(default)]
    pub marks: Vec<serde_json::Value>,
    /// The write fault's words, if writing stopped on one.
    #[serde(default)]
    pub fault: Option<String>,
    /// What the writer did, from its own record (`capture.json`), once the recording
    /// is finalized: so the stream's description holds it wherever it is read.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub writer: Option<WriterRecord>,
    /// Time-zero convention: [`T0_TRIGGER`] or [`T0_START`].
    pub t0_convention: String,
    /// Channels per interleaved frame.
    pub n_channels: usize,
    /// The acquisition and analysis selection at record time (its rate the file's).
    pub config: AcquisitionConfig,
}

/// What the capture writer did for a recording, as its `capture.json` states it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WriterRecord {
    /// The writer's ring depth, in chunks.
    pub ring_capacity: usize,
    pub chunks_written: u64,
    pub chunks_dropped: u64,
    /// The flushes and syncs to the disk.
    pub flushes: u64,
    pub free_space_at_start_bytes: Option<u64>,
    pub free_space_floor_bytes: u64,
}

fn recording_kind() -> String {
    RECORDING_KIND.to_owned()
}

/// The station facts of a recording, for its record.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct StationFacts {
    /// The recording's name as the service gave it (the folder name when empty).
    pub name: String,
    /// What began it: `start`, `manual` or `level` (`manual` when empty).
    pub trigger: String,
    /// The station's stated input group delay, frames. None when it states none.
    pub group_delay_frames: Option<f64>,
    /// The station frame of the file's first frame. With a pre-window it is the
    /// trigger's less the pre-window.
    pub first_station_frame: u64,
    /// The pre-window asked, frames.
    pub pre_frames_asked: u64,
}

/// Summary returned by [`RecordingWriter::finish`].
#[derive(Debug, Clone, PartialEq)]
pub struct RecordingSummary {
    /// The run directory (name may differ from the requested one after
    /// sanitizing / collision suffixing).
    pub run_dir: PathBuf,
    /// Frames actually written to `telemetry.f32`.
    pub frames_written: u64,
    /// Position-accurate drop records.
    pub gaps: Vec<GapRecord>,
    /// True only when NOTHING dropped: zero sink drop count AND zero gap
    /// records (a provable property, not a hope).
    pub gap_free: bool,
    /// Bytes of telemetry written (`frames_written * n_channels * 4`).
    pub bytes: u64,
}

/// The canonical recorder capture config: NATIVE rate, decimation 1 (the
/// recorder never writes decimated data), bounded ring of
/// [`DEFAULT_RING_CAPACITY`] chunks.
pub fn recorder_capture_config(acq: &AcquisitionConfig, n_channels: usize) -> CaptureConfig {
    CaptureConfig {
        n_channels,
        sample_rate_hz: acq.native_rate_hz,
        decimation: 1,
        ring_capacity: DEFAULT_RING_CAPACITY,
    }
}

/// How many whole seconds of native-rate recording fit in `free_bytes`.
///
/// Bytes a second are `n_channels * 4 * native_rate_hz`: four rows at 12 800 Hz are
/// 204 800 B/s, so one gigabyte holds about 81 minutes of them.
/// `free_bytes` stays a caller-supplied parameter - the `statfs` plumbing that
/// stats the data-root volume lives with the caller.
pub fn recorder_disk_budget_seconds(
    acq: &AcquisitionConfig,
    n_channels: usize,
    free_bytes: u64,
) -> u64 {
    disk_budget_max_seconds(&recorder_capture_config(acq, n_channels), free_bytes)
}

/// Sanitize a requested run name into a safe directory name: keep ASCII
/// alphanumerics, map separators (space, `-`, `_`, `.`, `/`, `\`) to a single
/// `_`, drop everything else, trim leading/trailing underscores (mirrors the
/// shaker-db filename rule). An all-punctuation name sanitizes to `"run"`.
fn sanitize_run_name(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    let mut last_us = false;
    for c in name.chars() {
        if c.is_ascii_alphanumeric() {
            out.push(c);
            last_us = false;
        } else if matches!(c, ' ' | '-' | '_' | '.' | '/' | '\\') && !last_us && !out.is_empty() {
            out.push('_');
            last_us = true;
        }
    }
    while out.ends_with('_') {
        out.pop();
    }
    if out.is_empty() {
        out.push_str("run");
    }
    out
}

fn write_recorder_sidecar(run_dir: &Path, sidecar: &RecorderSidecar) -> io::Result<()> {
    let mut json = serde_json::to_vec_pretty(sidecar)
        .map_err(|e| io::Error::other(format!("recording record serialize: {e}")))?;
    json.push(b'\n');
    // Whole, to a temporary name and renamed into place: a reader never finds half.
    hertzforge_capture::write_atomic(&run_dir.join(STREAM_FILE), &json)
}

/// What a recording states beyond its acquisition selection.
#[derive(Debug, Clone, PartialEq)]
pub struct WriterFacts {
    /// The rate asked of the station, Hz (the acquisition's rate when not given).
    pub requested_fs_hz: Option<f64>,
    /// The writer's ring depth, in chunks.
    pub ring_capacity: usize,
    /// The flush cadence and the free-space floor the writer keeps.
    pub durability: DurabilityConfig,
    /// The station facts the record states.
    pub station: StationFacts,
}

impl Default for WriterFacts {
    fn default() -> Self {
        Self {
            requested_fs_hz: None,
            ring_capacity: DEFAULT_RING_CAPACITY,
            durability: DurabilityConfig::default(),
            station: StationFacts::default(),
        }
    }
}

/// A running recording: the batching bridge onto the capture crate's [`CaptureSink`]
/// plus the recorder-owned sidecar lifecycle.
///
/// If the writer is dropped without [`RecordingWriter::finish`] (crash,
/// abort), the sink's own `Drop` stops its thread and `stream.json` stays
/// provisional (`clean: false`) - exactly what [`RecordingReader`] recovers.
pub struct RecordingWriter {
    sink: CaptureSink,
    run_dir: PathBuf,
    n_channels: usize,
    /// Batch size in frames (~100 ms at the native rate).
    chunk_frames: usize,
    /// Interleaved frames waiting for a full chunk.
    pending: Vec<f32>,
    /// Frames handed to the sink and ACCEPTED (== the file-frame position of
    /// the next accepted frame).
    frames_accepted: u64,
    /// All frames fed in (accepted + dropped).
    frames_fed: u64,
    gaps: Vec<GapRecord>,
    /// Marks noted inside the recording.
    marks: Vec<serde_json::Value>,
    /// The record as begun; finalized with the frames, gaps and fault at the end.
    record: RecorderSidecar,
}

impl RecordingWriter {
    /// Start a recording under `data_root/<sanitized run_name>/`, or the first free
    /// `<name>_<n>` when that folder exists.
    ///
    /// Order of operations: sanitize and de-collide the name, create the folder,
    /// write the provisional `stream.json` (`complete: false`) before any frame,
    /// then start the capture sink (at the acquisition's rate, no decimation, ring
    /// [`DEFAULT_RING_CAPACITY`]). If `pretrigger` is given, its pre-window frames are
    /// pushed first and the record states `pre_frames`, `trigger_station_frame` and
    /// t0 = `"trigger"`.
    ///
    /// The interleaved frame layout fed to [`RecordingWriter::push_frames`]
    /// must match `table.channels.len()`.
    pub fn start(
        data_root: &Path,
        run_name: &str,
        acq: &AcquisitionConfig,
        table: ChannelTable,
        pretrigger: Option<TriggerEvent>,
    ) -> io::Result<Self> {
        Self::start_with_ring_capacity(
            data_root,
            run_name,
            acq,
            table,
            pretrigger,
            DEFAULT_RING_CAPACITY,
        )
    }

    /// [`RecordingWriter::start`] with an explicit sink ring capacity (in
    /// chunks). Exposed for tests and tuning; production uses
    /// [`DEFAULT_RING_CAPACITY`].
    pub fn start_with_ring_capacity(
        data_root: &Path,
        run_name: &str,
        acq: &AcquisitionConfig,
        table: ChannelTable,
        pretrigger: Option<TriggerEvent>,
        ring_capacity: usize,
    ) -> io::Result<Self> {
        Self::start_with(
            data_root,
            run_name,
            acq,
            table,
            pretrigger,
            WriterFacts {
                ring_capacity,
                ..WriterFacts::default()
            },
        )
    }

    /// [`RecordingWriter::start`] with the recording's other facts stated.
    pub fn start_with(
        data_root: &Path,
        run_name: &str,
        acq: &AcquisitionConfig,
        table: ChannelTable,
        pretrigger: Option<TriggerEvent>,
        facts: WriterFacts,
    ) -> io::Result<Self> {
        let ring_capacity = facts.ring_capacity;
        let requested_fs_hz = facts.requested_fs_hz.unwrap_or(acq.native_rate_hz);
        let n_channels = table.channels.len();
        if n_channels == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "channel table has no channels",
            ));
        }
        if acq.native_rate_hz <= 0.0 || acq.native_rate_hz.is_nan() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "native_rate_hz must be positive",
            ));
        }

        // The sanitized name if free, else `<name>_2`, `<name>_3`, ...: claimed by
        // making the folder, so two recordings can never be handed one folder.
        let run_dir = hertzforge_capture::claim_dir(data_root, &sanitize_run_name(run_name), "_")?;
        let name = run_dir
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default();

        let station = facts.station.clone();
        let (pre_frames, trigger_station_frame, t0_convention) = match &pretrigger {
            Some(ev) => (
                ev.pretrigger_frames,
                ev.trigger_frame_global,
                T0_TRIGGER.to_string(),
            ),
            None => (0, station.first_station_frame, T0_START.to_string()),
        };
        let record = RecorderSidecar {
            kind: recording_kind(),
            complete: false,
            name: if station.name.is_empty() {
                name.clone()
            } else {
                station.name.clone()
            },
            trigger: if station.trigger.is_empty() {
                "manual".to_string()
            } else {
                station.trigger.clone()
            },
            requested_fs_hz,
            fs_hz: acq.native_rate_hz,
            group_delay_frames: station.group_delay_frames,
            rows: table.channels.iter().map(|c| c.index).collect(),
            units: table.channels.iter().map(|c| unit_name(&c.units)).collect(),
            channels: table
                .channels
                .iter()
                .map(|c| StreamChannel {
                    index: c.index,
                    unit: unit_name(&c.units),
                    description: c.description.clone(),
                })
                .collect(),
            first_station_frame: trigger_station_frame.saturating_sub(pre_frames),
            trigger_station_frame,
            pre_frames,
            pre_frames_asked: station.pre_frames_asked.max(pre_frames),
            frames: 0,
            gaps: Vec::new(),
            marks: Vec::new(),
            fault: None,
            writer: None,
            t0_convention,
            n_channels,
            config: acq.clone(),
        };

        // The provisional record hits disk BEFORE any data.
        write_recorder_sidecar(&run_dir, &record)?;

        let mut cfg = recorder_capture_config(acq, n_channels);
        cfg.ring_capacity = ring_capacity;
        let run_config_json = serde_json::to_string(acq)
            .map_err(|e| io::Error::other(format!("acquisition config serialize: {e}")))?;
        let sink =
            CaptureSink::start_durable_in(&run_dir, cfg, table, run_config_json, facts.durability)
                .map_err(io::Error::from)?;

        // ~100 ms of frames, rounded up to a power of two (2048 at 12 800 Hz).
        let chunk_frames = ((acq.native_rate_hz * 0.1).round() as usize)
            .next_power_of_two()
            .max(1);

        let mut writer = Self {
            sink,
            run_dir,
            n_channels,
            chunk_frames,
            pending: Vec::with_capacity(2 * chunk_frames * n_channels),
            frames_accepted: 0,
            frames_fed: 0,
            gaps: Vec::new(),
            marks: Vec::new(),
            record,
        };
        if let Some(ev) = pretrigger {
            let n = ev.pretrigger_frames as usize;
            debug_assert_eq!(
                ev.pretrigger.len(),
                n * n_channels,
                "pretrigger window layout must match the channel table"
            );
            writer.push_frames(&ev.pretrigger, n);
        }
        Ok(writer)
    }

    /// Feed interleaved frames (`frames[..n_frames * n_channels]`). Frames are
    /// batched into ~100 ms chunks before hitting the sink ring;
    /// a partial chunk stays pending until [`RecordingWriter::finish`]. When
    /// the sink ring is full the chunk is DROPPED (the feeder never blocks)
    /// and a position-accurate [`GapRecord`] is kept.
    pub fn push_frames(&mut self, frames: &[f32], n_frames: usize) {
        debug_assert!(
            frames.len() >= n_frames * self.n_channels,
            "push_frames slice shorter than n_frames * n_channels"
        );
        self.pending
            .extend_from_slice(&frames[..n_frames * self.n_channels]);
        self.frames_fed += n_frames as u64;

        let chunk_len = self.chunk_frames * self.n_channels;
        let full_chunks = self.pending.len() / chunk_len;
        for c in 0..full_chunks {
            let chunk = &self.pending[c * chunk_len..(c + 1) * chunk_len];
            if self.sink.push(chunk, self.chunk_frames) {
                self.frames_accepted += self.chunk_frames as u64;
            } else {
                self.gaps.push(GapRecord {
                    at_frame: self.frames_accepted,
                    dropped_frames: self.chunk_frames as u64,
                });
            }
        }
        self.pending.drain(..full_chunks * chunk_len);
    }

    /// The run directory (post-sanitize, post-collision name).
    pub fn run_dir(&self) -> &Path {
        &self.run_dir
    }

    /// The batching chunk size in frames (~100 ms at the native rate).
    pub fn chunk_frames(&self) -> usize {
        self.chunk_frames
    }

    /// Gap records so far.
    pub fn gaps(&self) -> &[GapRecord] {
        &self.gaps
    }

    /// Frames fed in so far (accepted + dropped; excludes the pending partial
    /// chunk only in the sense that pending frames are counted as fed but not
    /// yet pushed).
    pub fn frames_fed(&self) -> u64 {
        self.frames_fed
    }

    /// Frames accepted by the sink ring so far.
    pub fn frames_accepted(&self) -> u64 {
        self.frames_accepted
    }

    /// Channels per interleaved frame.
    pub fn n_channels(&self) -> usize {
        self.n_channels
    }

    /// Note marks that fell inside this recording, for its record.
    pub fn note_marks(&mut self, marks: Vec<serde_json::Value>) {
        self.marks.extend(marks);
    }

    /// Note frames this recording never received (the queue to the record thread
    /// could not take them), at the file position they would have started at.
    pub fn note_gap(&mut self, gap: GapRecord) {
        self.gaps.push(gap);
    }

    /// Frames the writer thread has written to `telemetry.f32` so far.
    pub fn frames_written(&self) -> u64 {
        self.sink.frames_written()
    }

    /// The fault that stopped the writer, in its own words, if any. Read live: a
    /// write that failed, a sync that failed, or the free space under the floor.
    pub fn fault(&self) -> Option<String> {
        self.sink.fault()
    }

    /// Flush the pending partial chunk, finish the sink (writes
    /// `capture.json`), and finalize `stream.json` (`complete: true` + final
    /// gap list).
    pub fn finish(mut self) -> io::Result<RecordingSummary> {
        // Flush the partial chunk through the same drop-accounted path.
        if !self.pending.is_empty() {
            let n_frames = self.pending.len() / self.n_channels;
            let pending = std::mem::take(&mut self.pending);
            if self.sink.push(&pending, n_frames) {
                self.frames_accepted += n_frames as u64;
            } else {
                self.gaps.push(GapRecord {
                    at_frame: self.frames_accepted,
                    dropped_frames: n_frames as u64,
                });
            }
        }

        let capture_sidecar = self.sink.finish()?;
        let gap_free = self.gaps.is_empty() && capture_sidecar.chunks_dropped == 0;

        let mut record = self.record.clone();
        record.complete = true;
        record.frames = capture_sidecar.frames_written;
        record.gaps = self.gaps.clone();
        record.fault = capture_sidecar.fault.clone();
        record.marks = std::mem::take(&mut self.marks);
        record.writer = Some(WriterRecord {
            ring_capacity: capture_sidecar.config.ring_capacity,
            chunks_written: capture_sidecar.chunks_written,
            chunks_dropped: capture_sidecar.chunks_dropped,
            flushes: capture_sidecar.flushes,
            free_space_at_start_bytes: capture_sidecar.free_space_at_start_bytes,
            free_space_floor_bytes: capture_sidecar.free_space_floor_bytes,
        });
        write_recorder_sidecar(&self.run_dir, &record)?;

        Ok(RecordingSummary {
            run_dir: self.run_dir,
            frames_written: capture_sidecar.frames_written,
            gaps: self.gaps,
            gap_free,
            bytes: capture_sidecar.frames_written * self.n_channels as u64 * 4,
        })
    }
}

/// Everything a reviewer needs to interpret an opened recording.
#[derive(Debug, Clone, PartialEq)]
pub struct RecordingInfo {
    /// Sample rate of the frames in the file (native; recorder writes
    /// decimation 1 only).
    pub rate_hz: f64,
    /// Channels per interleaved frame.
    pub n_channels: usize,
    /// Frame count - derived from the FILE SIZE, never from a sidecar.
    pub frames: u64,
    /// `frames / rate_hz`.
    pub duration_s: f64,
    /// [`T0_TRIGGER`] or [`T0_START`].
    pub t0_convention: String,
    /// The trigger frame in the trigger engine's global counter (diagnostic).
    pub trigger_frame_global: Option<u64>,
    /// Pre-trigger frames at the start of the file; in FILE coordinates the
    /// trigger sample sits at this index.
    pub pretrigger_frames: u64,
    /// Position-accurate drop records from the recorder sidecar.
    pub gaps: Vec<GapRecord>,
    /// The recorder sidecar's clean flag (false for unclean/recovered runs and
    /// for legacy runs judged only by `capture.json` presence).
    pub clean: bool,
    /// True when `capture.json` was missing and the run was recovered from the
    /// provisional `stream.json` + the file size.
    pub recovered: bool,
    /// Present when a sidecar's frame count disagrees with the file size; the
    /// file wins, and this string states both numbers.
    pub metadata_mismatch: Option<String>,
    /// Human-readable status: `"clean"`, `"unclean"`, or `"recovered (unclean)"`.
    pub status: String,
}

/// A reader over a run directory (`telemetry.f32` + sidecars). Region reads
/// are chunked seeks; the whole file is never loaded.
pub struct RecordingReader {
    file: std::fs::File,
    info: RecordingInfo,
    /// The writer's record, when present (channel table, EU context).
    capture_sidecar: Option<CaptureSidecar>,
    /// The recorder sidecar, when present.
    recorder_sidecar: Option<RecorderSidecar>,
}

impl RecordingReader {
    /// Open a run directory.
    ///
    /// Normal path: both `capture.json` and `stream.json` exist.
    /// CRASH RECOVERY: `capture.json` MISSING but a provisional
    /// `stream.json` exists - channels/rate come from `stream.json`,
    /// frames from the `telemetry.f32` size, status `"recovered (unclean)"`.
    /// Plain captures (only `capture.json`) also open, with t0 =
    /// `"start"` and no gap info.
    ///
    /// SANITY: when `capture.json` claims a frame count, it is
    /// checked against the file size. On disagreement the FILE is trusted and
    /// [`RecordingInfo::metadata_mismatch`] describes both numbers.
    pub fn open(run_dir: &Path) -> io::Result<Self> {
        let bin_path = run_dir.join("telemetry.f32");
        let file = std::fs::File::open(&bin_path)?;
        let file_bytes = file.metadata()?.len();

        let capture_sidecar: Option<CaptureSidecar> =
            match std::fs::read_to_string(run_dir.join("capture.json")) {
                Ok(text) => Some(serde_json::from_str(&text).map_err(|e| {
                    io::Error::new(io::ErrorKind::InvalidData, format!("capture.json: {e}"))
                })?),
                Err(e) if e.kind() == io::ErrorKind::NotFound => None,
                Err(e) => return Err(e),
            };
        let recorder_sidecar: Option<RecorderSidecar> =
            match std::fs::read_to_string(run_dir.join(STREAM_FILE)) {
                Ok(text) => Some(serde_json::from_str(&text).map_err(|e| {
                    io::Error::new(io::ErrorKind::InvalidData, format!("{STREAM_FILE}: {e}"))
                })?),
                Err(e) if e.kind() == io::ErrorKind::NotFound => None,
                Err(e) => return Err(e),
            };

        // Channels + rate: the recorder sidecar is authoritative when present
        // (it exists from before the first data byte); else the writer's.
        let (n_channels, rate_hz) = match (&recorder_sidecar, &capture_sidecar) {
            (Some(r), _) => (r.n_channels, r.fs_hz),
            (None, Some(c)) => (c.config.n_channels, c.config.sample_rate_hz),
            (None, None) => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "no record found (neither stream.json nor capture.json)",
                ));
            }
        };
        if n_channels == 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "sidecar claims zero channels",
            ));
        }

        // The FILE is the authority on frame count.
        let frame_bytes = n_channels as u64 * 4;
        let frames = file_bytes / frame_bytes;
        let mut mismatch: Option<String> = None;
        if file_bytes % frame_bytes != 0 {
            mismatch = Some(format!(
                "telemetry.f32 is {file_bytes} bytes, not a whole number of \
                 {n_channels}-channel frames; trailing partial frame ignored \
                 (using {frames} frames)"
            ));
        }
        if let Some(cap) = &capture_sidecar {
            if cap.frames_written != frames {
                mismatch = Some(format!(
                    "capture.json claims {} frames ({} bytes) but telemetry.f32 \
                     holds {} frames ({} bytes); trusting the file",
                    cap.frames_written,
                    cap.frames_written * frame_bytes,
                    frames,
                    file_bytes
                ));
            }
        }

        let recovered = capture_sidecar.is_none();
        let clean = match &recorder_sidecar {
            Some(r) => r.complete,
            // A plain capture: capture.json presence is the best signal.
            None => capture_sidecar.is_some(),
        };
        let status = if recovered {
            "recovered (unclean)".to_string()
        } else if clean {
            "clean".to_string()
        } else {
            "unclean".to_string()
        };

        let (t0_convention, trigger_frame_global, pretrigger_frames, gaps) = match &recorder_sidecar
        {
            Some(r) => (
                r.t0_convention.clone(),
                (r.t0_convention == T0_TRIGGER).then_some(r.trigger_station_frame),
                r.pre_frames,
                r.gaps.clone(),
            ),
            None => (T0_START.to_string(), None, 0, Vec::new()),
        };

        let info = RecordingInfo {
            rate_hz,
            n_channels,
            frames,
            duration_s: frames as f64 / rate_hz,
            t0_convention,
            trigger_frame_global,
            pretrigger_frames,
            gaps,
            clean,
            recovered,
            metadata_mismatch: mismatch,
            status,
        };
        Ok(Self {
            file,
            info,
            capture_sidecar,
            recorder_sidecar,
        })
    }

    /// The interpreted recording info.
    pub fn info(&self) -> &RecordingInfo {
        &self.info
    }

    /// The writer's record (channel table / EU context), when present.
    pub fn capture_sidecar(&self) -> Option<&CaptureSidecar> {
        self.capture_sidecar.as_ref()
    }

    /// The recorder sidecar, when present.
    pub fn recorder_sidecar(&self) -> Option<&RecorderSidecar> {
        self.recorder_sidecar.as_ref()
    }

    /// Read `n_frames` interleaved frames starting at `start_frame` via a
    /// direct seek (`byte = frame * n_channels * 4` - the file is never loaded
    /// whole). Requests past EOF are clamped: the returned vector holds only
    /// the frames that exist.
    pub fn read_region(&mut self, start_frame: u64, n_frames: usize) -> io::Result<Vec<f32>> {
        if start_frame >= self.info.frames {
            return Ok(Vec::new());
        }
        let avail = (self.info.frames - start_frame) as usize;
        let n = n_frames.min(avail);
        let n_ch = self.info.n_channels;
        self.file
            .seek(SeekFrom::Start(start_frame * n_ch as u64 * 4))?;
        let mut bytes = vec![0u8; n * n_ch * 4];
        self.file.read_exact(&mut bytes)?;
        Ok(bytes
            .as_chunks::<4>()
            .0
            .iter()
            .map(|b| f32::from_le_bytes(*b))
            .collect())
    }

    /// Read one channel's samples over a frame region (deinterleaved).
    pub fn read_channel_region(
        &mut self,
        ch: usize,
        start_frame: u64,
        n_frames: usize,
    ) -> io::Result<Vec<f32>> {
        let n_ch = self.info.n_channels;
        if ch >= n_ch {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                format!("channel {ch} out of range (recording has {n_ch} channels)"),
            ));
        }
        let region = self.read_region(start_frame, n_frames)?;
        Ok(region.chunks_exact(n_ch).map(|frame| frame[ch]).collect())
    }

    /// A display-only min/max envelope of one channel: the recording is split
    /// into up to `n_columns` equal frame spans and each span's (min, max) is
    /// returned, via a CHUNKED sequential scan (never the whole file at once).
    /// Fewer than `n_columns` pairs come back when the recording has fewer
    /// frames than columns.
    pub fn overview(&mut self, ch: usize, n_columns: usize) -> io::Result<Vec<(f32, f32)>> {
        let n_ch = self.info.n_channels;
        if ch >= n_ch {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                format!("channel {ch} out of range (recording has {n_ch} channels)"),
            ));
        }
        let frames = self.info.frames;
        if n_columns == 0 || frames == 0 {
            return Ok(Vec::new());
        }
        let col_width = frames.div_ceil(n_columns as u64);
        let n_cols_used = frames.div_ceil(col_width) as usize;
        let mut out: Vec<(f32, f32)> = vec![(f32::INFINITY, f32::NEG_INFINITY); n_cols_used];

        // Chunked scan: 64k frames per read.
        const SCAN_FRAMES: u64 = 65_536;
        self.file.seek(SeekFrom::Start(0))?;
        let mut frame_idx: u64 = 0;
        let mut bytes = vec![0u8; (SCAN_FRAMES as usize) * n_ch * 4];
        while frame_idx < frames {
            let this = (frames - frame_idx).min(SCAN_FRAMES) as usize;
            let byte_len = this * n_ch * 4;
            self.file.read_exact(&mut bytes[..byte_len])?;
            for f in 0..this {
                let off = (f * n_ch + ch) * 4;
                let v = f32::from_le_bytes([
                    bytes[off],
                    bytes[off + 1],
                    bytes[off + 2],
                    bytes[off + 3],
                ]);
                let col = ((frame_idx + f as u64) / col_width) as usize;
                let (lo, hi) = &mut out[col];
                if v < *lo {
                    *lo = v;
                }
                if v > *hi {
                    *hi = v;
                }
            }
            frame_idx += this as u64;
        }
        Ok(out)
    }

    /// The time of a FILE frame index, honoring the t0 convention:
    /// with t0 = `"trigger"`, t=0 is the trigger sample (file frame
    /// `pretrigger_frames`) and earlier frames have NEGATIVE time; with
    /// t0 = `"start"`, t=0 is file frame 0.
    pub fn time_of_frame(&self, frame: u64) -> f64 {
        let f = frame as f64;
        if self.info.t0_convention == T0_TRIGGER {
            (f - self.info.pretrigger_frames as f64) / self.info.rate_hz
        } else {
            f / self.info.rate_hz
        }
    }
}

/// A unit's name as the wire states it.
pub fn unit_name(u: &hertzforge_channel_table::Units) -> String {
    use hertzforge_channel_table::Units;
    match u {
        Units::AccelG => "g".to_string(),
        Units::VelocityIps => "in/s".to_string(),
        Units::DisplacementMil => "mil".to_string(),
        Units::ForceLbf => "lbf".to_string(),
        Units::VoltageV => "V".to_string(),
        Units::Custom(s) => s.clone(),
    }
}
