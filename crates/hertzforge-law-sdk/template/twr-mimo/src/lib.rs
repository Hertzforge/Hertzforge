//! A MIMO TWR control law: each drive corrected from one paired control
//! through that pair's own response, the worked example a law author starts
//! from. The law itself is in `law.rs`; this file only exports it across the
//! law interface.

pub mod law;

hertzforge_law_sdk::export_twr_mimo_law!(law::Paired);
