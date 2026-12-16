//! Error type for the DT9837A backend and its mapping onto [`hertzforge_hal::HalError`].

use hertzforge_hal::HalError;
use std::fmt;

/// Everything that can go wrong inside `hertzforge-hal-dt9837`.
///
/// The cases have different operator meanings and different treatments upstream,
/// so they are kept apart rather than folded into one string:
///
/// - [`DtError::DriverNotAvailable`]: the driver library is not on this host (or,
///   on Windows, its binding is not built). A normal state on a machine without
///   the library, surfaced as "no driver", never as simulated data.
/// - [`DtError::MissingSymbol`]: the library loaded but lacks an entry point.
/// - [`DtError::NoDevice`]: the driver works and found no usable module.
/// - [`DtError::Driver`]: the `uldaq` driver refused, with its own code and text.
/// - [`DtError::OpenLayers`]: DT-Open Layers refused, with its `ECODE` and text.
///   Kept apart from `Driver` because the two libraries' numbers overlap and
///   mean different things.
/// - [`DtError::Disconnected`]: the module was live and the link is gone.
/// - [`DtError::Overrun`] / [`DtError::Underrun`]: a scan lost data or ran dry.
/// - [`DtError::Config`]: Hertzforge's own configuration is inconsistent; the
///   driver was never asked.
/// - [`DtError::Unsupported`]: an operation this backend does not offer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DtError {
    /// No driver library could be loaded on this host.
    DriverNotAvailable {
        /// Library names that were tried, or why none was.
        tried: String,
        /// Loader detail for each name tried.
        detail: String,
    },
    /// The library loaded but does not export `symbol`.
    MissingSymbol {
        symbol: &'static str,
        detail: String,
    },
    /// The driver works but no usable module was found.
    NoDevice(String),
    /// The driver returned an error code.
    Driver {
        code: i32,
        text: String,
        /// What Hertzforge was doing, so the text has a subject.
        context: String,
    },
    /// DT-Open Layers returned an error code.
    OpenLayers {
        code: u32,
        text: String,
        /// What Hertzforge was doing.
        context: String,
    },
    /// The module was live and the link to it is lost (USB unplug).
    Disconnected(String),
    /// An input scan lost samples: the device, or the reader, fell behind.
    Overrun(String),
    /// The output reached the end of the drive the host had written.
    Underrun(String),
    /// Hertzforge's own configuration is inconsistent.
    Config(String),
    /// An operation this backend does not offer.
    Unsupported(&'static str),
}

impl DtError {
    /// A configuration error from anything displayable.
    pub fn config(msg: impl Into<String>) -> Self {
        DtError::Config(msg.into())
    }
}

impl fmt::Display for DtError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DtError::DriverNotAvailable { tried, detail } => {
                write!(f, "DT9837A driver not available (tried: {tried})")?;
                if !detail.is_empty() {
                    write!(f, ": {detail}")?;
                }
                Ok(())
            }
            DtError::MissingSymbol { symbol, detail } => {
                write!(f, "the driver library is missing symbol `{symbol}`")?;
                if !detail.is_empty() {
                    write!(f, ": {detail}")?;
                }
                Ok(())
            }
            DtError::NoDevice(s) => write!(f, "{s}"),
            DtError::Driver {
                code,
                text,
                context,
            } => {
                write!(f, "DT9837A driver error {code} during {context}")?;
                if !text.is_empty() {
                    write!(f, ": {text}")?;
                }
                Ok(())
            }
            DtError::OpenLayers {
                code,
                text,
                context,
            } => {
                write!(f, "DT9837A DT-Open Layers error {code} during {context}")?;
                if !text.is_empty() {
                    write!(f, ": {text}")?;
                }
                Ok(())
            }
            DtError::Disconnected(s) => write!(f, "DT9837A disconnected: {s}"),
            DtError::Overrun(s) => write!(f, "DT9837A input overrun: {s}"),
            DtError::Underrun(s) => write!(f, "DT9837A output underrun: {s}"),
            DtError::Config(s) => write!(f, "DT9837A backend configuration error: {s}"),
            DtError::Unsupported(s) => write!(f, "DT9837A backend: unsupported: {s}"),
        }
    }
}

impl std::error::Error for DtError {}

impl From<DtError> for HalError {
    fn from(e: DtError) -> HalError {
        match &e {
            // The loader diagnosis survives the hop: `DriverNotAvailable` owns a String.
            DtError::DriverNotAvailable { .. } => HalError::DriverNotAvailable(e.to_string()),
            DtError::MissingSymbol { .. } => HalError::Io(e.to_string()),
            DtError::NoDevice(_) => HalError::Io(e.to_string()),
            DtError::Driver { code, .. } if crate::driver::is_device_gone(*code) => {
                HalError::Disconnected(e.to_string())
            }
            DtError::Driver { .. } => HalError::Io(e.to_string()),
            // The binding maps its link-lost codes to `Disconnected` itself.
            DtError::OpenLayers { .. } => HalError::Io(e.to_string()),
            // Its own stop class upstream: a run may be live with no link to command it.
            DtError::Disconnected(_) => HalError::Disconnected(e.to_string()),
            DtError::Overrun(_) | DtError::Underrun(_) => HalError::Io(e.to_string()),
            DtError::Config(_) => HalError::Config(e.to_string()),
            DtError::Unsupported(s) => HalError::Unsupported(s),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// RED-MUTATION: map `DriverNotAvailable` to `HalError::Unsupported` and the
    /// detail is lost; the assertions below go red.
    #[test]
    fn driver_absent_maps_to_driver_not_available_and_keeps_the_loader_detail() {
        let e = DtError::DriverNotAvailable {
            tried: "libuldaq.1.dylib".into(),
            detail: "image not found".into(),
        };
        match HalError::from(e) {
            HalError::DriverNotAvailable(s) => {
                assert!(s.contains("libuldaq.1.dylib"), "{s}");
                assert!(s.contains("image not found"), "{s}");
            }
            other => panic!("expected DriverNotAvailable, got {other:?}"),
        }
    }

    #[test]
    fn each_kind_maps_to_its_hal_class() {
        assert!(matches!(
            HalError::from(DtError::config("x")),
            HalError::Config(_)
        ));
        assert!(matches!(
            HalError::from(DtError::Disconnected("unplugged".into())),
            HalError::Disconnected(_)
        ));
        assert!(matches!(
            HalError::from(DtError::Overrun("lapped".into())),
            HalError::Io(_)
        ));
        assert!(matches!(
            HalError::from(DtError::Unsupported("tach")),
            HalError::Unsupported("tach")
        ));
        assert!(matches!(
            HalError::from(DtError::NoDevice("no DT9837A found".into())),
            HalError::Io(_)
        ));
    }

    #[test]
    fn a_device_gone_code_maps_to_disconnected_and_an_ordinary_one_to_io() {
        let gone = DtError::Driver {
            code: crate::driver::ERR_DEV_NOT_CONNECTED,
            text: "Device not connected or connection lost".into(),
            context: "ulDaqInScanStatus".into(),
        };
        assert!(matches!(HalError::from(gone), HalError::Disconnected(_)));
        let refused = DtError::Driver {
            code: crate::driver::ERR_BAD_RATE,
            text: "Invalid sample rate".into(),
            context: "ulAOutScan".into(),
        };
        assert!(matches!(HalError::from(refused), HalError::Io(_)));
    }
}
