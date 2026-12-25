//! Every input's range against the samples it reads, for a module that plays a record:
//! a sample at [`INPUT_OVERLOAD_FRACTION`] of its row's range is an input overload, and
//! what was measured from there on is not the response.

use crate::INPUT_OVERLOAD_FRACTION;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use serde::{Deserialize, Serialize};

/// The first sample of an input that reached the overload point.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct InputOverload {
    /// The channel table index of the row.
    pub channel: u32,
    /// The sample's magnitude, the row's units.
    pub value: f64,
    /// The magnitude that counts as an overload, the row's units.
    pub limit: f64,
    /// The frame it was read at, from the first frame given.
    pub at_frame: usize,
}

impl std::fmt::Display for InputOverload {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "input overload on channel {}: a sample read {:.4}, at or over {:.0} % of the \
             channel's range ({:.4})",
            self.channel,
            self.value,
            100.0 * INPUT_OVERLOAD_FRACTION,
            self.limit
        )
    }
}

/// The range of each input of a channel table, in input slot order (the enabled rows
/// that are not Drive rows, in table order).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct InputRanges(Vec<(u32, f64)>);

impl InputRanges {
    /// The ranges `table` states. A row whose range is not a positive number has no
    /// overload point and is never named.
    pub fn of(table: &ChannelTable) -> Self {
        InputRanges(
            table
                .channels
                .iter()
                .filter(|c| c.enabled && c.role != ChannelRole::Drive)
                .map(|c| (c.index, INPUT_OVERLOAD_FRACTION * c.range_max))
                .collect(),
        )
    }

    /// The first overload in an interleaved block, one sample per input in each frame.
    pub fn in_block(&self, block: &[f32]) -> Option<InputOverload> {
        if self.0.is_empty() {
            return None;
        }
        block
            .chunks_exact(self.0.len())
            .enumerate()
            .find_map(|(i, f)| self.in_frame(i, f.iter().map(|v| f64::from(*v))))
    }

    /// The overload in one frame's samples, `frame` being its number.
    fn in_frame(&self, frame: usize, values: impl Iterator<Item = f64>) -> Option<InputOverload> {
        self.0
            .iter()
            .zip(values)
            .find_map(|(&(channel, limit), v)| {
                (limit.is_finite() && limit > 0.0 && v.abs() >= limit).then_some(InputOverload {
                    channel,
                    value: v.abs(),
                    limit,
                    at_frame: frame,
                })
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_channel_table::Channel;

    fn table() -> ChannelTable {
        let mut t = ChannelTable::new();
        for (index, role, range) in [
            (1, ChannelRole::Control, 10.0),
            (2, ChannelRole::Drive, 1.0),
            (3, ChannelRole::Monitor, 5.0),
            (4, ChannelRole::Monitor, 0.0),
        ] {
            let mut c = Channel::new(index);
            c.role = role;
            c.range_max = range;
            t.channels.push(c);
        }
        t
    }

    #[test]
    fn the_first_sample_over_its_own_rows_range_is_named() {
        let r = InputRanges::of(&table());
        // Slots: channel 1 (10), channel 3 (5), channel 4 (no range).
        assert_eq!(r.in_block(&[9.79, 4.89, 99.0]), None);
        let o = r
            .in_block(&[9.0, 0.0, 0.0, 0.0, -4.95, 0.0, 9.9, 0.0, 0.0])
            .unwrap();
        assert_eq!((o.channel, o.at_frame), (3, 1));
        assert!((o.limit - 4.9).abs() < 1e-9 && (o.value - 4.95).abs() < 1e-6);
        assert!(o.to_string().contains("input overload on channel 3"));
    }

    #[test]
    fn a_row_switched_off_takes_no_slot() {
        let mut t = table();
        t.channels[0].enabled = false;
        let o = InputRanges::of(&t).in_block(&[5.0, 0.0]).unwrap();
        assert_eq!(o.channel, 3);
    }
}
