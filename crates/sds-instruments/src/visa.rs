//! VISA (GPIB, USBTMC and the rest through a system VISA library): not in this build.
//! An instrument the station list gives with `driver` `visa` is left out at the
//! service's start, and the instrument list says why.

use crate::{Error, Instrument};

/// The driver's name in the station list.
pub const DRIVER: &str = "visa";

/// Always the "not available" error: no VISA library is loaded by this build.
pub fn open(resource: &str) -> Result<Box<dyn Instrument>, Error> {
    Err(Error::NotAvailable(format!(
        "VISA is not available in this build, so \"{resource}\" cannot be opened. Reach the \
         instrument with the scpi driver over TCP or serial where it has one."
    )))
}

#[cfg(test)]
mod tests {
    #[test]
    fn visa_says_it_is_not_available() {
        let e = super::open("GPIB0::5::INSTR").err().unwrap();
        assert_eq!(e.reason(), "not_available");
        assert!(e.to_string().contains("GPIB0::5::INSTR"));
    }
}
