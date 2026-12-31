//! SCPI over USB: the USB Test and Measurement Class (USBTMC), the way most bench
//! meters, sources and scopes take SCPI on their USB port. No vendor driver and no
//! VISA library: the link speaks the class's bulk messages itself, on `nusb`.
//!
//! Station list transport: `{"usb": "VVVV:PPPP"}` or `{"usb": "VVVV:PPPP:SERIAL"}`,
//! the vendor and product ids in hexadecimal and, where two alike instruments share a
//! station, the serial number the instrument reports. Everything else (terminator,
//! readings, commands, error checking) is the SCPI driver's ([`crate::scpi`]).
//!
//! The framing ([`out_message`], [`request_in`], [`InHeader`]) and the link
//! ([`UsbtmcLink`]) work over [`Pipes`], the two bulk endpoints and the class's clear
//! request; [`NusbPipes`] is the real device's and a test gives its own. Every transfer
//! is bounded by the deadline the SCPI driver passes. A transfer that fails or times
//! out sends the class's clear, so the instrument drops what it was doing, and the
//! driver then closes the link; the next call opens the device again and clears it
//! first, so an answer that arrives late is never taken for the next query's.
//!
//! Platform notes. macOS and Windows with the WinUSB driver need nothing more. On
//! Linux the kernel's own `usbtmc` driver is detached from the interface while the
//! link holds it, and the user needs write access to the device (a udev rule). A
//! Windows instrument bound to a vendor's VISA driver is not reachable this way.

use crate::scpi::Link;
use crate::Error;
use std::io;
use std::time::{Duration, Instant};

/// The interface class and subclass of a USBTMC interface.
pub const CLASS: u8 = 0xFE;
pub const SUBCLASS: u8 = 0x03;

/// The bulk message ids the link uses.
const DEV_DEP_MSG_OUT: u8 = 1;
const DEV_DEP_MSG_IN: u8 = 2;
/// Class control requests.
const INITIATE_CLEAR: u8 = 5;
const CHECK_CLEAR_STATUS: u8 = 6;
/// Control request status values.
const STATUS_SUCCESS: u8 = 0x01;
const STATUS_PENDING: u8 = 0x02;

/// The header every bulk message starts with.
pub const HEADER: usize = 12;
/// The most bytes one request asks the instrument for. A longer answer comes in
/// several messages, each asked for in turn.
pub const MAX_IN: u32 = 64 * 1024;

/// Which instrument on the bus: vendor and product ids, and the serial number when
/// given.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UsbAddress {
    pub vendor: u16,
    pub product: u16,
    pub serial: Option<String>,
}

impl UsbAddress {
    /// `VVVV:PPPP` or `VVVV:PPPP:SERIAL`, ids in hexadecimal (a `0x` before each is
    /// taken too).
    pub fn parse(s: &str) -> Result<UsbAddress, String> {
        let bad = || {
            format!(
                "\"{s}\" is not a USB address: give \"VVVV:PPPP\" or \"VVVV:PPPP:SERIAL\", \
                 the vendor and product ids in hexadecimal"
            )
        };
        let mut parts = s.splitn(3, ':');
        let hex = |p: Option<&str>| -> Result<u16, String> {
            let p = p.ok_or_else(bad)?;
            let p = p
                .strip_prefix("0x")
                .or_else(|| p.strip_prefix("0X"))
                .unwrap_or(p);
            if p.is_empty() || p.len() > 4 {
                return Err(bad());
            }
            u16::from_str_radix(p, 16).map_err(|_| bad())
        };
        let vendor = hex(parts.next())?;
        let product = hex(parts.next())?;
        let serial = match parts.next() {
            None => None,
            Some(sn) if !sn.is_empty() && !sn.chars().any(char::is_control) => Some(sn.to_owned()),
            Some(_) => return Err(bad()),
        };
        Ok(UsbAddress {
            vendor,
            product,
            serial,
        })
    }
}

impl UsbAddress {
    /// Whether this address names the instrument at `found`: a serial number counts only
    /// where this address gives one.
    pub fn is(&self, found: &UsbAddress) -> bool {
        self.vendor == found.vendor
            && self.product == found.product
            && (self.serial.is_none() || self.serial == found.serial)
    }
}

/// An instrument on USB now, as the bus names it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Connected {
    pub address: UsbAddress,
    /// Its maker and product as the device gives them, or its address.
    pub title: String,
}

/// Every USBTMC instrument on the bus. None is opened.
pub fn connected() -> Result<Vec<Connected>, String> {
    use nusb::MaybeFuture;
    Ok(nusb::list_devices()
        .wait()
        .map_err(|e| format!("the USB devices could not be listed: {e}"))?
        .filter(|d| {
            d.interfaces()
                .any(|i| i.class() == CLASS && i.subclass() == SUBCLASS)
        })
        .map(|d| {
            let address = UsbAddress {
                vendor: d.vendor_id(),
                product: d.product_id(),
                serial: d.serial_number().map(str::to_owned),
            };
            let words: Vec<&str> = [d.manufacturer_string(), d.product_string()]
                .into_iter()
                .flatten()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .collect();
            Connected {
                title: if words.is_empty() {
                    address.to_string()
                } else {
                    words.join(" ")
                },
                address,
            }
        })
        .collect())
}

impl std::fmt::Display for UsbAddress {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{:04x}:{:04x}", self.vendor, self.product)?;
        if let Some(sn) = &self.serial {
            write!(f, ":{sn}")?;
        }
        Ok(())
    }
}

/// A bulk-out message carrying `data`: the header, the data, and zero bytes to the
/// next multiple of four. `eom` marks the message's last transfer.
pub fn out_message(tag: u8, data: &[u8], eom: bool) -> Vec<u8> {
    let mut m = Vec::with_capacity(HEADER + data.len() + 3);
    m.extend_from_slice(&[DEV_DEP_MSG_OUT, tag, !tag, 0]);
    m.extend_from_slice(&(data.len() as u32).to_le_bytes());
    m.extend_from_slice(&[u8::from(eom), 0, 0, 0]);
    m.extend_from_slice(data);
    while !m.len().is_multiple_of(4) {
        m.push(0);
    }
    m
}

/// The bulk-out request for an answer of at most `max` bytes.
pub fn request_in(tag: u8, max: u32) -> [u8; HEADER] {
    let n = max.to_le_bytes();
    [
        DEV_DEP_MSG_IN,
        tag,
        !tag,
        0,
        n[0],
        n[1],
        n[2],
        n[3],
        0,
        0,
        0,
        0,
    ]
}

/// The header of a bulk-in answer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InHeader {
    pub tag: u8,
    /// The answer's bytes after the header, not counting alignment bytes.
    pub size: u32,
    /// The instrument's message ends with this answer.
    pub eom: bool,
}

impl InHeader {
    /// The header at the start of `b`, which must answer the request tagged `tag`.
    pub fn parse(b: &[u8], tag: u8) -> Result<InHeader, String> {
        if b.len() < HEADER {
            return Err(format!(
                "the answer is {} bytes, shorter than its header",
                b.len()
            ));
        }
        if b[0] != DEV_DEP_MSG_IN {
            return Err(format!(
                "the answer's message id is {}, not {DEV_DEP_MSG_IN}",
                b[0]
            ));
        }
        if b[2] != !b[1] {
            return Err("the answer's tag and its inverse disagree".into());
        }
        if b[1] != tag {
            return Err(format!(
                "the answer is tagged {}, not {tag}: it belongs to an earlier request",
                b[1]
            ));
        }
        Ok(InHeader {
            tag,
            size: u32::from_le_bytes([b[4], b[5], b[6], b[7]]),
            eom: b[8] & 1 == 1,
        })
    }
}

/// The two bulk endpoints of a USBTMC interface and its clear request.
pub trait Pipes: Send {
    /// Send `bytes` on bulk-out within `timeout`.
    fn bulk_out(&mut self, bytes: &[u8], timeout: Duration) -> io::Result<()>;
    /// One bulk-in transfer of at most `max` bytes (a multiple of
    /// [`Pipes::packet_size`]) within `timeout`; it ends early at a short packet.
    fn bulk_in(&mut self, max: usize, timeout: Duration) -> io::Result<Vec<u8>>;
    /// The bulk-in endpoint's packet size.
    fn packet_size(&self) -> usize;
    /// The class's clear: the instrument drops its input and output buffers.
    fn clear(&mut self, timeout: Duration) -> io::Result<()>;
}

fn left(deadline: Instant) -> io::Result<Duration> {
    let d = deadline.saturating_duration_since(Instant::now());
    if d.is_zero() {
        return Err(io::Error::new(io::ErrorKind::TimedOut, "no time left"));
    }
    Ok(d)
}

fn invalid(why: String) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, why)
}

/// A SCPI link over USBTMC: each line sent is one bulk-out message, and each receive
/// asks the instrument for its answer.
pub struct UsbtmcLink<P: Pipes> {
    pipes: P,
    /// The last tag used; tags run 1 to 255 and never 0.
    tag: u8,
    /// Bytes received and not yet given to the caller.
    pending: Vec<u8>,
    /// How long a clear may take after a failure.
    clear_timeout: Duration,
}

impl<P: Pipes> UsbtmcLink<P> {
    pub fn new(pipes: P) -> UsbtmcLink<P> {
        UsbtmcLink {
            pipes,
            tag: 0,
            pending: Vec::new(),
            clear_timeout: Duration::from_millis(500),
        }
    }

    pub fn pipes(&self) -> &P {
        &self.pipes
    }

    fn next_tag(&mut self) -> u8 {
        self.tag = if self.tag == 255 { 1 } else { self.tag + 1 };
        self.tag
    }

    /// After a failure: clear the instrument (its own failure is not reported, the
    /// first one is) and drop anything half received.
    fn failed<T>(&mut self, e: io::Error) -> io::Result<T> {
        self.pending.clear();
        let _ = self.pipes.clear(self.clear_timeout);
        Err(e)
    }

    fn ask(&mut self, deadline: Instant) -> io::Result<(Vec<u8>, bool)> {
        let tag = self.next_tag();
        self.pipes
            .bulk_out(&request_in(tag, MAX_IN), left(deadline)?)?;
        let packet = self.pipes.packet_size().max(1);
        let want = (HEADER + MAX_IN as usize + 3).div_ceil(packet) * packet;
        // The answer may come in several transfers, each ending at a short packet;
        // gather them until the header is whole, then until the data is.
        let mut got = self.pipes.bulk_in(want, left(deadline)?)?;
        while !got.is_empty() && got.len() < HEADER {
            let more = self.pipes.bulk_in(want, left(deadline)?)?;
            if more.is_empty() {
                break;
            }
            got.extend_from_slice(&more);
        }
        let h = InHeader::parse(&got, tag).map_err(invalid)?;
        if h.size > MAX_IN {
            return Err(invalid(format!(
                "the answer says it is {} bytes, more than the {MAX_IN} asked for",
                h.size
            )));
        }
        let size = h.size as usize;
        let mut data = got[HEADER..].to_vec();
        while data.len() < size {
            let more = self.pipes.bulk_in(want, left(deadline)?)?;
            if more.is_empty() {
                return Err(invalid(format!(
                    "the answer stopped at {} of its {size} bytes",
                    data.len()
                )));
            }
            data.extend_from_slice(&more);
        }
        data.truncate(size);
        Ok((data, h.eom))
    }
}

impl<P: Pipes> Link for UsbtmcLink<P> {
    fn send(&mut self, bytes: &[u8], deadline: Instant) -> io::Result<()> {
        self.pending.clear();
        let tag = self.next_tag();
        let m = out_message(tag, bytes, true);
        let r = left(deadline).and_then(|t| self.pipes.bulk_out(&m, t));
        match r {
            Ok(()) => Ok(()),
            Err(e) => self.failed(e),
        }
    }

    fn recv(&mut self, buf: &mut [u8], deadline: Instant) -> io::Result<usize> {
        while self.pending.is_empty() {
            match self.ask(deadline) {
                Ok((data, eom)) => {
                    if data.is_empty() && eom {
                        return self.failed(invalid("the instrument answered nothing".into()));
                    }
                    self.pending = data;
                }
                Err(e) => return self.failed(e),
            }
        }
        let n = buf.len().min(self.pending.len());
        buf[..n].copy_from_slice(&self.pending[..n]);
        self.pending.drain(..n);
        Ok(n)
    }
}

/// The USBTMC interface of a real device, through `nusb`.
pub struct NusbPipes {
    interface: nusb::Interface,
    number: u8,
    out: nusb::Endpoint<nusb::transfer::Bulk, nusb::transfer::Out>,
    inp: nusb::Endpoint<nusb::transfer::Bulk, nusb::transfer::In>,
    packet: usize,
}

fn usb_io(what: &str, e: impl std::fmt::Display) -> io::Error {
    io::Error::other(format!("{what}: {e}"))
}

fn transfer_io(e: nusb::transfer::TransferError) -> io::Error {
    match e {
        nusb::transfer::TransferError::Cancelled => {
            io::Error::new(io::ErrorKind::TimedOut, "no answer in time")
        }
        nusb::transfer::TransferError::Disconnected => io::Error::new(
            io::ErrorKind::NotConnected,
            "the instrument was disconnected",
        ),
        e => io::Error::other(e.to_string()),
    }
}

impl NusbPipes {
    /// Open the instrument at `address` and claim its USBTMC interface. Exactly one
    /// instrument must match; two alike need the serial number.
    pub fn open(address: &UsbAddress) -> Result<NusbPipes, Error> {
        use nusb::MaybeFuture;
        let at = |why: String| Error::Io(format!("USB {address}: {why}"));
        let found: Vec<nusb::DeviceInfo> = nusb::list_devices()
            .wait()
            .map_err(|e| at(format!("the USB devices could not be listed: {e}")))?
            .filter(|d| d.vendor_id() == address.vendor && d.product_id() == address.product)
            .filter(|d| match &address.serial {
                Some(sn) => d.serial_number() == Some(sn.as_str()),
                None => true,
            })
            .collect();
        let info = match found.as_slice() {
            [one] => one,
            [] => return Err(at("no such instrument is connected".into())),
            several => {
                let sns: Vec<&str> = several
                    .iter()
                    .map(|d| d.serial_number().unwrap_or("(none)"))
                    .collect();
                return Err(at(format!(
                    "{} instruments match; give the serial number (one of {})",
                    several.len(),
                    sns.join(", ")
                )));
            }
        };
        let number = info
            .interfaces()
            .find(|i| i.class() == CLASS && i.subclass() == SUBCLASS)
            .map(nusb::InterfaceInfo::interface_number)
            .ok_or_else(|| at("the instrument has no USBTMC interface".into()))?;
        let device = info
            .open()
            .wait()
            .map_err(|e| at(format!("it could not be opened: {e}")))?;
        #[cfg(any(target_os = "linux", target_os = "android"))]
        let claimed = device.detach_and_claim_interface(number).wait();
        #[cfg(not(any(target_os = "linux", target_os = "android")))]
        let claimed = device.claim_interface(number).wait();
        let interface = claimed.map_err(|e| {
            at(format!(
                "its USBTMC interface could not be claimed (another program may hold it): {e}"
            ))
        })?;
        let (out_addr, in_addr, packet) = {
            let d = interface
                .descriptor()
                .ok_or_else(|| at("its interface has no descriptor".into()))?;
            let bulk = |dir_in: bool| {
                d.endpoints().find(|e| {
                    e.transfer_type() == nusb::descriptors::TransferType::Bulk
                        && (e.address() & 0x80 != 0) == dir_in
                })
            };
            let o = bulk(false).ok_or_else(|| at("it has no bulk-out endpoint".into()))?;
            let i = bulk(true).ok_or_else(|| at("it has no bulk-in endpoint".into()))?;
            (o.address(), i.address(), i.max_packet_size())
        };
        let out = interface
            .endpoint(out_addr)
            .map_err(|e| at(format!("bulk-out: {e}")))?;
        let inp = interface
            .endpoint(in_addr)
            .map_err(|e| at(format!("bulk-in: {e}")))?;
        Ok(NusbPipes {
            interface,
            number,
            out,
            inp,
            packet,
        })
    }

    fn control_in(&self, request: u8, length: u16, timeout: Duration) -> io::Result<Vec<u8>> {
        use nusb::MaybeFuture;
        self.interface
            .control_in(
                nusb::transfer::ControlIn {
                    control_type: nusb::transfer::ControlType::Class,
                    recipient: nusb::transfer::Recipient::Interface,
                    request,
                    value: 0,
                    index: u16::from(self.number),
                    length,
                },
                timeout,
            )
            .wait()
            .map_err(transfer_io)
    }
}

impl Pipes for NusbPipes {
    fn bulk_out(&mut self, bytes: &[u8], timeout: Duration) -> io::Result<()> {
        let c = self.out.transfer_blocking(bytes.to_vec().into(), timeout);
        c.status.map_err(transfer_io)?;
        if c.actual_len != bytes.len() {
            return Err(io::Error::other(format!(
                "{} of {} bytes were sent",
                c.actual_len,
                bytes.len()
            )));
        }
        Ok(())
    }

    fn bulk_in(&mut self, max: usize, timeout: Duration) -> io::Result<Vec<u8>> {
        let c = self
            .inp
            .transfer_blocking(nusb::transfer::Buffer::new(max), timeout);
        c.status.map_err(transfer_io)?;
        let mut v = c.buffer.into_vec();
        v.truncate(c.actual_len);
        Ok(v)
    }

    fn packet_size(&self) -> usize {
        self.packet
    }

    fn clear(&mut self, timeout: Duration) -> io::Result<()> {
        use nusb::MaybeFuture;
        let deadline = Instant::now() + timeout;
        let s = self.control_in(INITIATE_CLEAR, 1, left(deadline)?)?;
        if s.first() != Some(&STATUS_SUCCESS) {
            return Err(usb_io("clear", format!("refused with status {s:?}")));
        }
        loop {
            let s = self.control_in(CHECK_CLEAR_STATUS, 2, left(deadline)?)?;
            match s.first() {
                Some(&STATUS_PENDING) => {
                    // The instrument holds bulk-in data it wants read first.
                    if s.get(1).is_some_and(|b| b & 1 == 1) {
                        let _ = self.bulk_in(self.packet.max(1), left(deadline)?);
                    } else {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                }
                Some(&STATUS_SUCCESS) => break,
                _ => return Err(usb_io("clear", format!("status {s:?}"))),
            }
        }
        self.out
            .clear_halt()
            .wait()
            .map_err(|e| usb_io("clearing bulk-out", e))
    }
}

/// Open and clear the instrument at `address`: the SCPI driver's link to it.
pub fn open(address: &UsbAddress, timeout: Duration) -> Result<Box<dyn Link>, Error> {
    let mut pipes = NusbPipes::open(address)?;
    pipes
        .clear(timeout)
        .map_err(|e| Error::Io(format!("USB {address}: the first clear failed: {e}")))?;
    Ok(Box::new(UsbtmcLink::new(pipes)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_address_without_a_serial_number_names_any_of_its_model() {
        let a = |s: &str| UsbAddress::parse(s).unwrap();
        let found = a("05e6:6500:04642258");
        assert!(a("05E6:6500").is(&found));
        assert!(a("05E6:6500:04642258").is(&found));
        assert!(!a("05E6:6500:1").is(&found));
        assert!(!a("05E6:2100").is(&found));
    }

    #[test]
    fn an_out_message_has_its_header_and_is_padded_to_four() {
        let m = out_message(7, b"*IDN?\n", true);
        assert_eq!(&m[..12], &[1, 7, 0xF8, 0, 6, 0, 0, 0, 1, 0, 0, 0]);
        assert_eq!(&m[12..18], b"*IDN?\n");
        assert_eq!(m.len(), 20);
        assert_eq!(&m[18..], &[0, 0]);
        assert_eq!(out_message(1, b"ABCD", false).len(), 16);
        assert_eq!(out_message(1, b"ABCD", false)[8], 0);
    }

    #[test]
    fn a_request_asks_for_its_size_under_its_tag() {
        assert_eq!(
            request_in(255, 0x0001_0000),
            [2, 255, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]
        );
    }

    #[test]
    fn an_answer_header_must_match_its_request() {
        let mut h = [2u8, 9, !9, 0, 5, 0, 0, 0, 1, 0, 0, 0];
        assert_eq!(
            InHeader::parse(&h, 9).unwrap(),
            InHeader {
                tag: 9,
                size: 5,
                eom: true
            }
        );
        assert!(InHeader::parse(&h, 8)
            .unwrap_err()
            .contains("earlier request"));
        assert!(InHeader::parse(&h[..11], 9).is_err());
        h[2] = 0;
        assert!(InHeader::parse(&h, 9).is_err());
        h[2] = !9;
        h[0] = 1;
        assert!(InHeader::parse(&h, 9).is_err());
    }

    #[test]
    fn a_usb_address_is_two_hex_ids_and_maybe_a_serial() {
        let a = UsbAddress::parse("1a2b:00FF").unwrap();
        assert_eq!((a.vendor, a.product, a.serial), (0x1a2b, 0x00ff, None));
        let a = UsbAddress::parse("0x1A2B:0x3c4d:SN-01:2").unwrap();
        assert_eq!(a.serial.as_deref(), Some("SN-01:2"));
        assert_eq!(a.to_string(), "1a2b:3c4d:SN-01:2");
        for bad in ["", "1a2b", "1a2b:", "12345:1", "xyz:1", "1:2:", "1:2:a\nb"] {
            assert!(UsbAddress::parse(bad).is_err(), "{bad:?}");
        }
    }
}
