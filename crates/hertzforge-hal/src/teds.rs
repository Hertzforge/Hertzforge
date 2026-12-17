//! A sensor's basic TEDS (IEEE 1451.4): the 64 bits every TEDS sensor carries
//! first in its memory, naming its maker, model, version and serial number.
//!
//! The layout, least significant bit first, as the standard publishes it:
//!
//! | Bits   | Width | Field            | Type                         |
//! |--------|-------|------------------|------------------------------|
//! | 0-13   | 14    | manufacturer id  | unsigned                     |
//! | 14-28  | 15    | model number     | unsigned                     |
//! | 29-33  | 5     | version letter   | a 5-bit character, A = 1     |
//! | 34-39  | 6     | version number   | unsigned                     |
//! | 40-63  | 24    | serial number    | unsigned                     |
//!
//! The memory holds the bits in that order from its first byte, so the eight
//! bytes read little-endian are the 64-bit word. Only the basic TEDS is read
//! here; the templates that follow it (sensitivity, calibration date) are not.
//! Nothing here writes a sensor's memory.

use serde::{Deserialize, Serialize};

/// What a basic TEDS says about its sensor.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Teds {
    /// The manufacturer's number, as the standard's register assigns them.
    pub manufacturer_id: u16,
    pub model_number: u16,
    /// The version letter; `None` for the code 0, no letter.
    pub version_letter: Option<char>,
    pub version_number: u8,
    pub serial_number: u32,
}

const MANUFACTURER_BITS: u32 = 14;
const MODEL_BITS: u32 = 15;
const LETTER_BITS: u32 = 5;
const VERSION_BITS: u32 = 6;
const SERIAL_BITS: u32 = 24;

fn field(word: u64, at: u32, width: u32) -> u64 {
    (word >> at) & ((1u64 << width) - 1)
}

/// A 5-bit character code as its letter: 1 to 26 are A to Z, and 27 to 31 the
/// five characters that follow Z in ASCII. 0 is no letter.
fn chr5(code: u8) -> Option<char> {
    (code != 0).then(|| char::from(b'@' + code))
}

fn chr5_code(c: Option<char>) -> Result<u64, String> {
    match c {
        None => Ok(0),
        Some(c) if ('A'..='_').contains(&c) => Ok(u64::from(c as u8 - b'@')),
        Some(c) => Err(format!(
            "the version letter {c:?} has no 5-bit code (A to Z, or none)"
        )),
    }
}

impl Teds {
    /// The basic TEDS from its 64-bit word. A word whose manufacturer id is all
    /// zeros or all ones is memory that was never written, and is refused.
    pub fn decode(word: u64) -> Result<Teds, String> {
        let manufacturer_id = field(word, 0, MANUFACTURER_BITS) as u16;
        if manufacturer_id == 0 || u64::from(manufacturer_id) == (1 << MANUFACTURER_BITS) - 1 {
            return Err(format!(
                "the basic TEDS {word:#018x} names no manufacturer (id {manufacturer_id}); the \
                 sensor's memory reads blank"
            ));
        }
        let mut at = MANUFACTURER_BITS;
        let model_number = field(word, at, MODEL_BITS) as u16;
        at += MODEL_BITS;
        let version_letter = chr5(field(word, at, LETTER_BITS) as u8);
        at += LETTER_BITS;
        let version_number = field(word, at, VERSION_BITS) as u8;
        at += VERSION_BITS;
        let serial_number = field(word, at, SERIAL_BITS) as u32;
        Ok(Teds {
            manufacturer_id,
            model_number,
            version_letter,
            version_number,
            serial_number,
        })
    }

    /// The basic TEDS from the first eight bytes of the sensor's memory.
    pub fn decode_bytes(bytes: [u8; 8]) -> Result<Teds, String> {
        Teds::decode(u64::from_le_bytes(bytes))
    }

    /// The 64-bit word these fields make; refused when one does not fit its
    /// width. For tests and the simulator: nothing writes a sensor.
    pub fn encode(&self) -> Result<u64, String> {
        let fit = |name: &str, v: u64, width: u32| {
            if v >> width == 0 {
                Ok(v)
            } else {
                Err(format!("the {name} {v} does not fit in {width} bits"))
            }
        };
        let mut word = fit(
            "manufacturer id",
            self.manufacturer_id.into(),
            MANUFACTURER_BITS,
        )?;
        let mut at = MANUFACTURER_BITS;
        word |= fit("model number", self.model_number.into(), MODEL_BITS)? << at;
        at += MODEL_BITS;
        word |= chr5_code(self.version_letter)? << at;
        at += LETTER_BITS;
        word |= fit("version number", self.version_number.into(), VERSION_BITS)? << at;
        at += VERSION_BITS;
        word |= fit("serial number", self.serial_number.into(), SERIAL_BITS)? << at;
        Ok(word)
    }

    /// The model as a sensor's label prints it: the number, then the version
    /// letter and number where there is a letter (`3021A2`).
    pub fn model(&self) -> String {
        match self.version_letter {
            Some(l) => format!("{}{l}{}", self.model_number, self.version_number),
            None => self.model_number.to_string(),
        }
    }

    /// Each field by name, as a record keeps TEDS content as read.
    pub fn fields(&self) -> Vec<(&'static str, String)> {
        vec![
            ("manufacturer_id", self.manufacturer_id.to_string()),
            ("model_number", self.model_number.to_string()),
            (
                "version_letter",
                self.version_letter.map(String::from).unwrap_or_default(),
            ),
            ("version_number", self.version_number.to_string()),
            ("serial_number", self.serial_number.to_string()),
        ]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A word laid out by hand from the table above, field by field, without
    /// the encoder.
    fn by_hand(mfr: u64, model: u64, letter: u64, version: u64, serial: u64) -> u64 {
        mfr | model << 14 | letter << 29 | version << 34 | serial << 40
    }

    #[test]
    fn a_word_laid_out_by_the_table_decodes_field_by_field() {
        // Manufacturer 43, model 3021, version B3, serial 123456.
        let word = by_hand(43, 3021, 2, 3, 123_456);
        let t = Teds::decode(word).unwrap();
        assert_eq!(t.manufacturer_id, 43);
        assert_eq!(t.model_number, 3021);
        assert_eq!(t.version_letter, Some('B'));
        assert_eq!(t.version_number, 3);
        assert_eq!(t.serial_number, 123_456);
        assert_eq!(t.model(), "3021B3");
        assert_eq!(t.encode().unwrap(), word);
    }

    #[test]
    fn every_field_at_its_widest_stays_in_its_own_bits() {
        // Each field all ones in turn, the others zero but a manufacturer: a field
        // that took a neighbour's bit would read the wrong value here.
        let full = by_hand(16_381, 0x7fff, 31, 63, 0xff_ffff);
        let t = Teds::decode(full).unwrap();
        assert_eq!(
            (
                t.manufacturer_id,
                t.model_number,
                t.version_letter,
                t.version_number
            ),
            (16_381, 32_767, Some('_'), 63)
        );
        assert_eq!(t.serial_number, 16_777_215);
        let only_serial = Teds::decode(by_hand(17, 0, 0, 0, 0xff_ffff)).unwrap();
        assert_eq!(
            (
                only_serial.model_number,
                only_serial.version_letter,
                only_serial.version_number
            ),
            (0, None, 0)
        );
        let only_version = Teds::decode(by_hand(17, 0, 0, 63, 0)).unwrap();
        assert_eq!(
            (only_version.serial_number, only_version.version_letter),
            (0, None)
        );
        let only_letter = Teds::decode(by_hand(17, 0, 26, 0, 0)).unwrap();
        assert_eq!(
            (
                only_letter.version_letter,
                only_letter.version_number,
                only_letter.model_number
            ),
            (Some('Z'), 0, 0)
        );
    }

    #[test]
    fn the_memory_bytes_are_the_word_least_significant_first() {
        let word = by_hand(43, 3021, 1, 0, 9_876_543);
        let bytes = word.to_le_bytes();
        // The manufacturer's low eight bits are the first byte in memory.
        assert_eq!(bytes[0], 43);
        // The serial number is the last three bytes.
        assert_eq!(
            u32::from(bytes[5]) | u32::from(bytes[6]) << 8 | u32::from(bytes[7]) << 16,
            9_876_543
        );
        assert_eq!(
            Teds::decode_bytes(bytes).unwrap(),
            Teds::decode(word).unwrap()
        );
    }

    #[test]
    fn blank_memory_is_refused() {
        assert!(Teds::decode(0).unwrap_err().contains("blank"));
        assert!(Teds::decode(u64::MAX).unwrap_err().contains("blank"));
    }

    #[test]
    fn a_field_too_wide_does_not_encode() {
        let t = Teds {
            manufacturer_id: 1 << 14,
            model_number: 1,
            version_letter: None,
            version_number: 0,
            serial_number: 1,
        };
        assert!(t.encode().unwrap_err().contains("manufacturer"));
        let t = Teds {
            manufacturer_id: 43,
            serial_number: 1 << 24,
            ..Teds::decode(by_hand(43, 1, 0, 0, 1)).unwrap()
        };
        assert!(t.encode().unwrap_err().contains("serial"));
        let t = Teds {
            version_letter: Some('a'),
            ..Teds::decode(by_hand(43, 1, 0, 0, 1)).unwrap()
        };
        assert!(t.encode().is_err());
    }
}
