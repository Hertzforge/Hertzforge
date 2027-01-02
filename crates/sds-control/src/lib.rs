//! `sds-control`: the control service of the structural dynamics suite.
//!
//! It runs the controller's closed-loop Random service (`hertzforge-random`) on the
//! simulator or on NI-DAQmx hardware, and serves the `sds/1` WebSocket protocol
//! (`schema/PROTOCOL.md`) on loopback:
//!
//! - [`codec`]: text and binary frame encoding and decoding, pinned to the golden
//!   frames in `schema/golden/`.
//! - [`protocol`]: message envelopes, error codes, request parsing.
//! - [`views`]: the viz kit's `spectrum` and `reading` views.
//! - [`profiles`]: demo random profiles defined by breakpoints, with their Sim plants.
//! - [`sim`]: one simulated run on its own thread, paced or unpaced (the `sim.*`
//!   methods, kept for the Simulate workspace's demonstrations).
//! - [`session`]: one controlling connection, observers, the lease and the orphan
//!   clock.
//! - [`station`]: the simulator and NI-DAQmx stations, built through the
//!   controller's station factory.
//! - [`table`]: the channel table and its validation.
//! - [`random`]: closed-loop Random through the controller's `RandomService`.
//! - [`mimo`]: MIMO Random: its setup, validation, driver trait and quantities.
//! - [`shock`]: classical shock: its configuration, the reference pulse, the run
//!   on the transient-run rails ([`pulse`]) and its views.
//! - [`srs`]: SRS shock: its configuration, the offline synthesis and its preview,
//!   the imports, the run on the same rails and its views.
//! - [`sine`]: Sine: its configuration, the profile's imports and views, the
//!   run's state and live frames, its subscriptions and the law check's results.
//! - [`twr`]: time waveform replication: its references and their preview, the
//!   configuration, the run on the transient-run rails and its views, its
//!   subscriptions and the law check.
//! - [`explorer`]: Explorer, the hand-steered sine: its configuration and its
//!   subscriptions.
//! - [`recorder`]: the Recorder, the inputs recorded with no drive: its
//!   configuration.
//! - [`playback`]: Playback, a drive file played open loop on every drive it maps
//!   to, every input and drive recorded: its configuration, the file's check and the run.
//! - [`laws`]: the control-law catalog on the wire.
//! - [`prerun`]: the pre-run checks a run takes when its identification is done.
//! - [`server`]: the WebSocket service, loopback only.
//! - [`seat_setting`], [`seat_acl`], [`seat_admin`], [`agent_seat`]: the agent
//!   seat's station setting, its file rules on Windows, its admin command and the
//!   agent listener (TLS, installed client certificates only, only while the
//!   setting is on); an agent connection's client is [`agent_client::AgentClient`].
//! - [`sequence`]: a series' sequence file, its checks, its digest and the
//!   providers its confirmation and instrument steps need.
//! - [`series`]: a signed test series run by rules: its steps, its two signatures
//!   and the rule for every outcome (docs/series.md). It carries nothing out:
//!   the `series.*` methods do, on the simulator only.
//!
//! Hardware is reached only through `hertzforge-station`, the controller's one
//! construction point; a run's `source` is `HARDWARE` only on physical NI devices,
//! as the driver states them (`tests/forbidden_deps.rs` holds the dependency line).
#![forbid(unsafe_code)]

pub mod agent_client;
pub mod agent_seat;
pub mod approvals;
pub mod arming;
pub mod calibrate;
pub mod codec;
pub mod config_members;
pub mod confirm_recipes;
pub mod explorer;
pub mod history;
pub mod interface;
pub mod judgment;
#[cfg(target_os = "macos")]
mod keep_awake;
pub mod laws;
pub mod level_switches;
pub mod limit_review;
pub mod mimo;
pub mod mimo_mixed;
pub mod mimo_shock;
pub mod mimo_sine;
pub mod mimo_twr;
pub mod mixed;
pub mod modal_test;
pub mod model_finder;
pub mod notify;
pub mod octave;
pub mod playback;
pub mod prerun;
pub mod profiles;
pub mod proposals;
pub mod protocol;
pub mod pulse;
pub mod random;
pub mod record;
pub mod recorder;
pub mod review;
pub mod seat;
pub mod seat_acl;
pub mod seat_admin;
pub mod seat_protected;
pub mod seat_setting;
pub mod sequence;
pub mod series;
pub mod series_build;
pub mod series_parts;
pub mod series_predict;
pub mod series_record;
pub mod server;
pub mod session;
pub mod shock;
pub mod sim;
pub mod sim_pace;
pub mod sim_plant;
pub mod sine;
pub mod srs;
pub mod station;
pub mod stored_model;
pub mod table;
pub mod table_keep;
#[cfg(test)]
#[path = "../tests/support/temp_folder.rs"]
mod temp_folder;
pub mod time_keep;
pub mod twr;
pub mod views;

/// Default bind address.
pub const DEFAULT_HOST: &str = "127.0.0.1";
/// Default port.
pub const DEFAULT_PORT: u16 = 8792;
/// Default port of a service in Simulate mode (`sds-control --simulate`), so it can
/// run beside the service that holds the hardware.
pub const DEFAULT_SIMULATE_PORT: u16 = 8793;
/// The folder, inside the data folder, a service in Simulate mode keeps as its own
/// data folder: its channel table and its runs.
pub const SIMULATE_DATA_DIR: &str = "simulate";
