//! The block file: arrays appended to it as it is made, and read back from it.

use crate::header::{ArrayRef, DType};
use crate::model::MAGIC;
use crate::{need, HermitianStack, MatrixStack, ModelError, C64};

/// `model.bin` as it is put together. Each array added gives the pointer the
/// header holds; an array that serves several levels is added once and its pointer
/// is used for each.
#[derive(Clone, Debug)]
pub struct Blocks {
    data: Vec<u8>,
}

impl Default for Blocks {
    fn default() -> Self {
        Blocks {
            data: MAGIC.to_vec(),
        }
    }
}

impl Blocks {
    /// An empty block file.
    pub fn new() -> Self {
        Blocks::default()
    }

    /// The bytes so far.
    pub fn bytes(&self) -> &[u8] {
        &self.data
    }

    pub(crate) fn into_bytes(self) -> Vec<u8> {
        self.data
    }

    fn add<const N: usize>(
        &mut self,
        dtype: DType,
        shape: &[usize],
        values: impl ExactSizeIterator<Item = [u8; N]>,
    ) -> Result<ArrayRef, ModelError> {
        let count = shape.iter().try_fold(1usize, |n, &d| n.checked_mul(d));
        need(count == Some(values.len()) && !values.len().eq(&0), || {
            format!(
                "an array of shape {shape:?} was given {} values; a stored array has one value \
                 per place and at least one",
                values.len()
            )
        })?;
        let offset = self.data.len();
        for v in values {
            self.data.extend_from_slice(&v);
        }
        let length = self.data.len() - offset;
        self.data.resize(self.data.len().next_multiple_of(8), 0);
        Ok(ArrayRef {
            dtype,
            shape: shape.to_vec(),
            offset: offset as u64,
            length: length as u64,
        })
    }

    /// Add doubles, the last dimension varying fastest.
    pub fn f64s(&mut self, shape: &[usize], values: &[f64]) -> Result<ArrayRef, ModelError> {
        self.add(DType::F8, shape, values.iter().map(|v| v.to_le_bytes()))
    }

    /// Add complex values.
    pub fn c64s(&mut self, shape: &[usize], values: &[C64]) -> Result<ArrayRef, ModelError> {
        let bytes = |v: &C64| {
            let mut b = [0u8; 16];
            b[..8].copy_from_slice(&v.re.to_le_bytes());
            b[8..].copy_from_slice(&v.im.to_le_bytes());
            b
        };
        self.add(DType::C16, shape, values.iter().map(bytes))
    }

    /// Add 32-bit integers.
    pub fn i32s(&mut self, shape: &[usize], values: &[i32]) -> Result<ArrayRef, ModelError> {
        self.add(DType::I4, shape, values.iter().map(|v| v.to_le_bytes()))
    }

    /// Add bytes.
    pub fn u8s(&mut self, shape: &[usize], values: &[u8]) -> Result<ArrayRef, ModelError> {
        self.add(DType::U1, shape, values.iter().map(|v| [*v]))
    }

    /// Add a Hermitian matrix per line, packed.
    pub fn hermitian(&mut self, g: &HermitianStack) -> Result<ArrayRef, ModelError> {
        self.c64s(&[g.lines(), HermitianStack::packed_len(g.n())], g.data())
    }

    /// Add a matrix per line.
    pub fn matrix(&mut self, m: &MatrixStack) -> Result<ArrayRef, ModelError> {
        let (lines, rows, cols) = m.dims();
        self.c64s(&[lines, rows, cols], m.data())
    }
}

/// The bytes a pointer names, once it is known to fit the file.
pub(crate) fn slice<'a>(
    bytes: &'a [u8],
    at: &ArrayRef,
    name: &str,
) -> Result<&'a [u8], ModelError> {
    let count = at
        .shape
        .iter()
        .try_fold(at.dtype.size(), |n, &d| n.checked_mul(d as u64));
    need(count == Some(at.length) && at.length > 0, || {
        format!(
            "{name}: {} bytes are not the length of a {:?} array of shape {:?}",
            at.length, at.dtype, at.shape
        )
    })?;
    need(
        at.offset >= MAGIC.len() as u64 && at.offset.is_multiple_of(8),
        || {
            format!(
                "{name}: the offset {} is not a multiple of 8 past the magic",
                at.offset
            )
        },
    )?;
    let end = at.offset.checked_add(at.length);
    end.filter(|&end| end <= bytes.len() as u64)
        .map(|end| &bytes[at.offset as usize..end as usize])
        .ok_or_else(|| {
            ModelError::Rule(format!(
                "{name}: the array at {} of {} bytes runs past the end of the block file ({} \
                 bytes)",
                at.offset,
                at.length,
                bytes.len()
            ))
        })
}

fn typed<'a>(
    bytes: &'a [u8],
    at: &ArrayRef,
    dtype: DType,
    name: &str,
) -> Result<&'a [u8], ModelError> {
    need(at.dtype == dtype, || {
        format!("{name}: the array is {:?}, not {dtype:?}", at.dtype)
    })?;
    slice(bytes, at, name)
}

pub(crate) fn f64s(bytes: &[u8], at: &ArrayRef, name: &str) -> Result<Vec<f64>, ModelError> {
    let raw = typed(bytes, at, DType::F8, name)?.as_chunks().0;
    Ok(raw.iter().map(|b| f64::from_le_bytes(*b)).collect())
}

pub(crate) fn c64s(bytes: &[u8], at: &ArrayRef, name: &str) -> Result<Vec<C64>, ModelError> {
    let raw = typed(bytes, at, DType::C16, name)?.as_chunks().0;
    let parts = raw.as_chunks::<2>().0.iter();
    let value =
        |[re, im]: &[[u8; 8]; 2]| C64::new(f64::from_le_bytes(*re), f64::from_le_bytes(*im));
    Ok(parts.map(value).collect())
}

pub(crate) fn i32s(bytes: &[u8], at: &ArrayRef, name: &str) -> Result<Vec<i32>, ModelError> {
    let raw = typed(bytes, at, DType::I4, name)?.as_chunks().0;
    Ok(raw.iter().map(|b| i32::from_le_bytes(*b)).collect())
}

pub(crate) fn u8s(bytes: &[u8], at: &ArrayRef, name: &str) -> Result<Vec<u8>, ModelError> {
    typed(bytes, at, DType::U1, name).map(<[u8]>::to_vec)
}

/// The packed Hermitian stack a pointer of shape `[lines, n (n + 1) / 2]` names.
pub(crate) fn hermitian(
    bytes: &[u8],
    at: &ArrayRef,
    n: usize,
    name: &str,
) -> Result<HermitianStack, ModelError> {
    HermitianStack::from_packed(at.shape[0], n, c64s(bytes, at, name)?)
        .map_err(|e| ModelError::Rule(format!("{name}: {e}")))
}

/// The matrix stack a pointer of shape `[lines, rows, columns]` names.
pub(crate) fn matrix(bytes: &[u8], at: &ArrayRef, name: &str) -> Result<MatrixStack, ModelError> {
    let &[lines, rows, cols] = at.shape.as_slice() else {
        return Err(ModelError::Rule(format!(
            "{name}: the shape {:?} is not a matrix per line",
            at.shape
        )));
    };
    MatrixStack::from_vec(lines, rows, cols, c64s(bytes, at, name)?)
        .map_err(|e| ModelError::Rule(format!("{name}: {e}")))
}
