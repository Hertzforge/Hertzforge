//! The decoder against messages built by hand from the guide's tables (BE 1872-15,
//! pages 74 to 87). No capture from a module exists yet, so nothing here shows that a
//! module sends what the guide says.

use hertzforge_lanxi_proto::stream::MAX_CONTENT_LEN;
use hertzforge_lanxi_proto::{
    DataType, Decoder, Descriptor, Message, StreamError, TimeStamp, VoltScale,
};

const SIGNAL_DATA: i16 = 1;
const DATA_QUALITY: i16 = 2;
const INTERPRETATION: i16 = 8;

/// 2^-17 s, one sample at 131,072 S/s, as the header's time stamp too.
const TIME: TimeStamp = TimeStamp {
    exponents: [17, 0, 0, 0],
    ticks: 45_620_142_821,
};

fn words(v: &[i16]) -> Vec<u8> {
    v.iter().flat_map(|w| w.to_le_bytes()).collect()
}

fn stamp(t: TimeStamp) -> Vec<u8> {
    [&t.exponents[..], &t.ticks.to_le_bytes()].concat()
}

/// A message with `extra` bytes appended to the header's fields.
fn message_with_header(kind: i16, extra: &[u8], content: &[u8]) -> Vec<u8> {
    [
        b"BK".to_vec(),
        words(&[20 + extra.len() as i16, kind, 0]),
        vec![0xAA; 4],
        stamp(TIME),
        extra.to_vec(),
        (content.len() as u32).to_le_bytes().to_vec(),
        content.to_vec(),
    ]
    .concat()
}

fn message(kind: i16, content: &[u8]) -> Vec<u8> {
    message_with_header(kind, &[], content)
}

/// One descriptor, its value padded to a 32-bit word with bytes that are not zero, so
/// padding read as a value would show.
fn descriptor(signal: i16, kind: i16, value: &[u8]) -> Vec<u8> {
    let mut d = words(&[signal, kind, 0, value.len() as i16]);
    d.extend_from_slice(value);
    d.resize(d.len().next_multiple_of(4), 0xEE);
    d
}

fn text(s: &str) -> Vec<u8> {
    [&(s.len() as i16).to_le_bytes()[..], s.as_bytes()].concat()
}

fn full_scale(range: f64) -> f64 {
    range * 10f64.powf(1.5 / 20.0)
}

/// What a module says about a 10 V input in volts at 131,072 S/s.
fn describe(signal: i16) -> Vec<u8> {
    [
        descriptor(signal, 1, &words(&[3])),
        descriptor(signal, 2, &full_scale(10.0).to_le_bytes()),
        descriptor(signal, 3, &0.5f64.to_le_bytes()),
        descriptor(
            signal,
            4,
            &stamp(TimeStamp {
                exponents: [17, 0, 0, 0],
                ticks: 1,
            }),
        ),
        descriptor(signal, 5, &text("V")),
        descriptor(signal, 6, &words(&[0])),
        descriptor(signal, 7, &words(&[1])),
    ]
    .concat()
}

fn samples(blocks: &[(i16, &[i32])]) -> Vec<u8> {
    let mut c = words(&[blocks.len() as i16, 0]);
    for (signal, counts) in blocks {
        c.extend(words(&[*signal, counts.len() as i16]));
        c.extend(counts.iter().flat_map(|v| v.to_le_bytes()[..3].to_vec()));
    }
    c
}

fn decode(bytes: &[u8]) -> Result<Vec<Message>, StreamError> {
    let mut d = Decoder::new();
    d.push(bytes);
    drain(&mut d)
}

fn drain(d: &mut Decoder) -> Result<Vec<Message>, StreamError> {
    let mut out = Vec::new();
    while let Some(m) = d.next_message()? {
        out.push(m);
    }
    Ok(out)
}

/// Two channels described, samples of both, then an overrun.
fn session() -> Vec<u8> {
    [
        message(INTERPRETATION, &describe(1)),
        message(INTERPRETATION, &describe(2)),
        message(
            SIGNAL_DATA,
            &samples(&[(1, &[1, -1, 8_388_607, -8_388_608]), (2, &[0x01_02_03])]),
        ),
        message(DATA_QUALITY, &words(&[2, 1, 16, 4, 2, 2 | 8, 4])),
    ]
    .concat()
}

#[test]
fn samples_keep_their_sign_order_and_signal() {
    let all = decode(&session()).unwrap();
    assert_eq!(all.len(), 4);
    let Message::SignalData { time, blocks } = &all[2] else {
        panic!("{:?}", all[2]);
    };
    assert_eq!(*time, TIME);
    assert_eq!(blocks.len(), 2);
    assert_eq!(blocks[0].signal, 1);
    assert_eq!(blocks[0].counts, [1, -1, 8_388_607, -8_388_608]);
    assert_eq!(blocks[1].signal, 2);
    assert_eq!(blocks[1].counts, [0x01_02_03]);
}

#[test]
fn a_described_signal_gives_volts_and_its_rate() {
    let mut d = Decoder::new();
    d.push(&session());
    drain(&mut d).unwrap();
    let info = d.signal(1);
    assert_eq!(info.data_type, Some(DataType::Int24));
    assert_eq!(info.unit.as_deref(), Some("V"));
    assert_eq!(info.vector_length, Some(0));
    assert_eq!(info.channel_type, Some(1));
    assert_eq!(info.period.unwrap().rate_hz(), Some(131_072.0));
    let scale = VoltScale::resolve(info, 10.0).unwrap();
    // A quarter of full scale on the 10 V range, plus the 0.5 V offset.
    assert!((scale.volts(2_097_152) - 3.471255568592546).abs() < 1e-12);
    assert_eq!(d.signals().map(|(id, _)| id).collect::<Vec<_>>(), [1, 2]);
}

#[test]
fn quality_flags_are_read_for_the_signal_they_name() {
    let all = decode(&session()).unwrap();
    let Message::DataQuality { signals, .. } = &all[3] else {
        panic!("{:?}", all[3]);
    };
    let q = signals[0].quality;
    assert_eq!(signals[0].signal, 1);
    assert_eq!(
        (q.overrun(), q.clipped(), q.invalid()),
        (true, false, false)
    );
    let q = signals[1].quality;
    assert_eq!(signals[1].signal, 2);
    assert_eq!((q.overrun(), q.clipped(), q.invalid()), (false, true, true));
}

#[test]
fn a_quality_flag_the_guide_does_not_name_is_not_valid() {
    let all = decode(&message(DATA_QUALITY, &words(&[2, 0, 32, 4, 1, 0, 4]))).unwrap();
    let Message::DataQuality { signals, .. } = &all[0] else {
        panic!("{:?}", all[0]);
    };
    assert_eq!(signals[0].signal, 0);
    assert!(!signals[0].quality.is_valid());
    assert!(signals[1].quality.is_valid());
}

#[test]
fn the_pieces_the_bytes_come_in_do_not_matter() {
    let bytes = session();
    let whole = decode(&bytes).unwrap();
    for size in [1, 3, 7, 24, 100] {
        let mut d = Decoder::new();
        let mut got = Vec::new();
        for piece in bytes.chunks(size) {
            d.push(piece);
            got.extend(drain(&mut d).unwrap());
        }
        assert_eq!(got, whole, "in pieces of {size}");
    }
}

#[test]
fn a_stream_cut_anywhere_waits_and_makes_nothing_up() {
    let bytes = session();
    let whole = decode(&bytes).unwrap();
    for cut in 0..bytes.len() {
        let got = decode(&bytes[..cut]).unwrap_or_else(|e| panic!("cut at {cut}: {e}"));
        assert!(got.len() < whole.len(), "cut at {cut}");
        assert_eq!(got, whole[..got.len()], "cut at {cut}");
    }
}

#[test]
fn a_longer_header_is_read_past() {
    let bytes = [
        message_with_header(INTERPRETATION, &[0x55; 12], &describe(1)),
        message_with_header(SIGNAL_DATA, &[0x55; 3], &samples(&[(1, &[-5])])),
    ]
    .concat();
    let all = decode(&bytes).unwrap();
    let Message::SignalData { time, blocks } = &all[1] else {
        panic!("{:?}", all[1]);
    };
    assert_eq!((*time, &blocks[0].counts[..]), (TIME, &[-5][..]));
}

#[test]
fn an_unknown_message_and_an_unknown_descriptor_are_skipped() {
    // Type 11 is CAN data; its 48 bytes are the length in the guide's example (page 84).
    let described = [descriptor(1, 99, &[1, 2, 3, 4, 5]), describe(1)].concat();
    let bytes = [
        message(11, &[0xFF; 48]),
        message(INTERPRETATION, &described),
        message(SIGNAL_DATA, &samples(&[(1, &[7])])),
    ]
    .concat();
    let all = decode(&bytes).unwrap();
    assert_eq!(all[0], Message::Other { message_type: 11 });
    let Message::Interpretation { descriptors, .. } = &all[1] else {
        panic!("{:?}", all[1]);
    };
    assert_eq!(descriptors[0], (1, Descriptor::Other(99)));
    assert_eq!(descriptors.len(), 8);
    assert!(matches!(&all[2], Message::SignalData { blocks, .. } if blocks[0].counts == [7]));
}

#[test]
fn a_descriptor_for_signal_0_reaches_every_signal() {
    let mut d = Decoder::new();
    d.push(&message(INTERPRETATION, &describe(1)));
    d.push(&message(
        INTERPRETATION,
        &[
            descriptor(0, 2, &2.0f64.to_le_bytes()),
            descriptor(0, 1, &words(&[3])),
        ]
        .concat(),
    ));
    d.push(&message(
        INTERPRETATION,
        &descriptor(3, 3, &0.1f64.to_le_bytes()),
    ));
    drain(&mut d).unwrap();
    // One named before, one named after, one never named.
    for id in [1, 3, 9] {
        assert_eq!(d.signal(id).scale_factor, Some(2.0), "signal {id}");
        assert_eq!(d.signal(id).data_type, Some(DataType::Int24), "signal {id}");
    }
    assert_eq!(d.signal(1).offset, Some(0.5));
    assert_eq!(d.signal(3).offset, Some(0.1));
    assert_eq!(d.signal(9).offset, None);
}

/// Every refusal, by the message a person would read.
#[test]
fn a_damaged_stream_is_refused_and_says_why() {
    let known = message(INTERPRETATION, &describe(1));
    let with = |kind, content: &[u8]| [known.clone(), message(kind, content)].concat();
    let edit = |at: usize, to: &[u8]| {
        let mut m = message(SIGNAL_DATA, &samples(&[(1, &[7])]));
        m[at..at + to.len()].copy_from_slice(to);
        [known.clone(), m].concat()
    };
    let nan = descriptor(1, 2, &f64::NAN.to_le_bytes());
    let vector = [describe(1), descriptor(1, 6, &words(&[3]))].concat();
    let int16 = [describe(1), descriptor(1, 1, &words(&[2]))].concat();
    let typed = |d: &[u8]| {
        [
            message(INTERPRETATION, d),
            message(SIGNAL_DATA, &samples(&[(1, &[7])])),
        ]
        .concat()
    };
    let cases: Vec<(Vec<u8>, &str)> = vec![
        (edit(0, b"KB"), "starts with 4b 42, not BK"),
        (edit(2, &19i16.to_le_bytes()), "a header length of 19 bytes"),
        (
            edit(2, &(-1i16).to_le_bytes()),
            "a header length of 65535 bytes",
        ),
        (
            edit(24, &u32::MAX.to_le_bytes()),
            "a message of 4294967295 bytes",
        ),
        (with(1, &words(&[0, 0])), "a number of signals of 0"),
        (with(1, &words(&[-1, 0])), "a number of signals of -1"),
        (with(1, &words(&[1, 0, 1, 0])), "a number of values of 0"),
        (with(1, &words(&[1, 0, 1, -4])), "a number of values of -4"),
        (with(1, &words(&[1, 0, 1, 2, 0])), "ends before its samples"),
        (
            with(1, &words(&[2, 0, 1, 2, 0, 0, 0])),
            "ends before its signal id",
        ),
        (
            with(1, &words(&[1, 0, 1, 2, 0, 0, 0, 0])),
            "2 bytes more than",
        ),
        (
            with(1, &samples(&[(0, &[7])])),
            "samples for no signal (id 0)",
        ),
        (
            with(1, &samples(&[(5, &[7])])),
            "samples for signal 5 before the module said",
        ),
        (with(2, &words(&[2, 1, 0, 4])), "ends before its signal id"),
        (with(2, &words(&[1, 1, 0, 4, 9])), "2 bytes more than"),
        (with(8, &nan), "a signal's scale factor is not one"),
        (with(8, &words(&[1, 2, 0, -8])), "a value length of -8"),
        (
            with(8, &words(&[1, 2, 0, 4, 0, 0])),
            "ends before its scale factor",
        ),
        (
            with(8, &words(&[1, 2, 0, 8, 0, 0])),
            "ends before its descriptor value",
        ),
        (
            with(8, &descriptor(1, 1, &[3, 0, 0, 0])),
            "2 bytes more than",
        ),
        (
            with(8, &descriptor(1, 5, &words(&[-1]))),
            "a signal's unit is not one",
        ),
        (
            with(8, &descriptor(1, 5, &[2, 0, 0xC3, 0x28])),
            "a signal's unit is not one",
        ),
        (typed(&vector), "signal 1 has 3 values to a sample"),
        (
            typed(&int16),
            "signal 1 has samples of type Other(2), not 24-bit",
        ),
    ];
    for (bytes, says) in cases {
        let e = decode(&bytes).expect_err(says).to_string();
        assert!(e.contains(says), "wanted {says:?}, got {e:?}");
    }
}

#[test]
fn a_length_past_the_limit_is_refused_before_its_bytes_are_waited_for() {
    let mut head = message(SIGNAL_DATA, &[]);
    let at = head.len() - 4;
    head[at..].copy_from_slice(&(MAX_CONTENT_LEN as u32).to_le_bytes());
    assert_eq!(decode(&head), Ok(vec![]));
    head[at..].copy_from_slice(&(MAX_CONTENT_LEN as u32 + 1).to_le_bytes());
    assert_eq!(
        decode(&head),
        Err(StreamError::ContentLength(MAX_CONTENT_LEN as u32 + 1))
    );
}

#[test]
fn a_refused_stream_stays_refused() {
    let mut d = Decoder::new();
    d.push(b"XX");
    let first = d.next_message().unwrap_err();
    d.push(&session());
    assert_eq!(d.next_message(), Err(first));
}

/// Damage in every byte, and noise: a refusal or a wait, never a panic, and never a
/// decoder that gives messages without end.
#[test]
fn no_bytes_make_it_panic() {
    let good = session();
    for at in 0..good.len() {
        for flip in [0x01, 0x80, 0xFF] {
            let mut bytes = good.clone();
            bytes[at] ^= flip;
            if let Ok(got) = decode(&bytes) {
                assert!(got.len() <= 4, "byte {at} flipped by {flip:#x}");
            }
        }
    }
    let mut x = 0x9E37_79B9_7F4A_7C15u64;
    for _ in 0..20_000 {
        let mut content = [0u8; 40];
        for b in &mut content {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            // Small numbers, so counts and lengths are often plausible.
            *b = if x & 0x300 == 0 {
                x as u8
            } else {
                (x as u8) & 0x03
            };
        }
        for kind in [SIGNAL_DATA, DATA_QUALITY, INTERPRETATION] {
            let _ = decode(&[message(8, &describe(1)), message(kind, &content)].concat());
        }
    }
}
