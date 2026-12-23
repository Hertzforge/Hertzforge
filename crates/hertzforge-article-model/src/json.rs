//! The JSON text of a header: parsed to exact numbers, and its canonical form.
//!
//! A model is named by a hash over its parsed header, so the hash is only as good
//! as the parser's last bit. `serde_json` reads a decimal to the nearest double
//! only with a feature that would change every crate of the workspace, so this
//! module reads the text itself: a small strict parser that takes each number
//! through `str::parse::<f64>`, which is correctly rounded. It also refuses what
//! the format refuses and `serde_json` lets through: a name twice in one object.

use crate::ModelError;
use serde_json::{Map, Number, Value};
use sha2::{Digest, Sha256};

/// Deepest nesting accepted, so a hostile file cannot exhaust the stack.
const MAX_DEPTH: usize = 128;

/// The largest integer every program holds exactly as a double, 2^53, in digits.
const LARGEST_INTEGER: &str = "9007199254740992";

/// A parsed JSON value. Members keep the order they were written in.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum Json {
    Null,
    Bool(bool),
    Number(f64),
    Text(String),
    /// The items, and the byte offset of the closing bracket in the text.
    List(Vec<Json>, usize),
    Object(Vec<(String, Json)>),
}

impl Json {
    /// Parse a whole text.
    pub(crate) fn parse(text: &str) -> Result<Json, ModelError> {
        let mut p = Parser { text, at: 0 };
        let value = p.value(0)?;
        p.space();
        if p.at != text.len() {
            return Err(p.error("there is more text after the value"));
        }
        Ok(value)
    }

    /// The member `name` of an object.
    pub(crate) fn get(&self, name: &str) -> Option<&Json> {
        match self {
            Json::Object(members) => members.iter().find(|(k, _)| k == name).map(|(_, v)| v),
            _ => None,
        }
    }

    /// The same value for `serde`. A whole number is handed over as an integer
    /// however it was spelled, since `5` and `5.0` are the same to the format.
    pub(crate) fn to_value(&self) -> Value {
        match self {
            Json::Null => Value::Null,
            Json::Bool(b) => Value::Bool(*b),
            Json::Number(x) if x.fract() == 0.0 && x.abs() <= 9_007_199_254_740_992.0 => {
                Value::Number(Number::from(*x as i64))
            }
            Json::Number(x) => Number::from_f64(*x).map_or(Value::Null, Value::Number),
            Json::Text(s) => Value::String(s.clone()),
            Json::List(items, _) => Value::Array(items.iter().map(Json::to_value).collect()),
            Json::Object(members) => Value::Object(
                members
                    .iter()
                    .map(|(k, v)| (k.clone(), v.to_value()))
                    .collect::<Map<_, _>>(),
            ),
        }
    }

    /// Append the canonical form.
    pub(crate) fn canonical(&self, out: &mut Vec<u8>) {
        match self {
            Json::Null => out.extend_from_slice(b"null"),
            Json::Bool(true) => out.extend_from_slice(b"true"),
            Json::Bool(false) => out.extend_from_slice(b"false"),
            Json::Number(x) => {
                // Negative zero is written as zero.
                let bits = if *x == 0.0 { 0 } else { x.to_bits() };
                out.extend_from_slice(format!("#{bits:016x}").as_bytes());
            }
            Json::Text(s) => canonical_text(s, out),
            Json::List(items, _) => {
                out.push(b'[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(b',');
                    }
                    item.canonical(out);
                }
                out.push(b']');
            }
            Json::Object(members) => {
                let mut sorted: Vec<&(String, Json)> = members.iter().collect();
                sorted.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));
                out.push(b'{');
                for (i, (name, value)) in sorted.into_iter().enumerate() {
                    if i > 0 {
                        out.push(b',');
                    }
                    canonical_text(name, out);
                    out.push(b':');
                    value.canonical(out);
                }
                out.push(b'}');
            }
        }
    }

    /// The content hash of a header: over every member but `content_hash`.
    pub(crate) fn content_hash(&self) -> String {
        let covered = match self {
            Json::Object(members) => Json::Object(
                members
                    .iter()
                    .filter(|(k, _)| k != "content_hash")
                    .cloned()
                    .collect(),
            ),
            other => other.clone(),
        };
        let mut form = Vec::new();
        covered.canonical(&mut form);
        sha256(&form)
    }
}

fn canonical_text(s: &str, out: &mut Vec<u8>) {
    out.push(b'"');
    for &b in s.as_bytes() {
        match b {
            b'"' => out.extend_from_slice(b"\\\""),
            b'\\' => out.extend_from_slice(b"\\\\"),
            0x08 => out.extend_from_slice(b"\\b"),
            b'\t' => out.extend_from_slice(b"\\t"),
            b'\n' => out.extend_from_slice(b"\\n"),
            0x0c => out.extend_from_slice(b"\\f"),
            b'\r' => out.extend_from_slice(b"\\r"),
            0..=0x1f => out.extend_from_slice(format!("\\u{b:04x}").as_bytes()),
            _ => out.push(b),
        }
    }
    out.push(b'"');
}

/// `sha256:` and the hex digest of some bytes.
pub fn sha256(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut s = String::with_capacity(7 + 64);
    s.push_str("sha256:");
    for b in digest {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

/// The canonical form of a JSON text: the bytes a content hash is taken over.
/// Spacing, member order and the spelling of a number make no difference to it.
pub fn canonical_form(text: &str) -> Result<Vec<u8>, ModelError> {
    let mut out = Vec::new();
    Json::parse(text)?.canonical(&mut out);
    Ok(out)
}

/// The content hash of a header's text, `sha256:<hex>`, over every member but
/// `content_hash` itself, members this software does not know included.
pub fn content_hash(text: &str) -> Result<String, ModelError> {
    Ok(Json::parse(text)?.content_hash())
}

struct Parser<'a> {
    text: &'a str,
    at: usize,
}

impl Parser<'_> {
    fn error(&self, what: &str) -> ModelError {
        let before = &self.text.as_bytes()[..self.at.min(self.text.len())];
        let line = before.iter().filter(|&&b| b == b'\n').count() + 1;
        ModelError::Json(format!("line {line}: {what}"))
    }

    fn peek(&self) -> Option<u8> {
        self.text.as_bytes().get(self.at).copied()
    }

    fn space(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.at += 1;
        }
    }

    fn eat(&mut self, b: u8) -> bool {
        let there = self.peek() == Some(b);
        self.at += usize::from(there);
        there
    }

    fn word(&mut self, word: &str, value: Json) -> Result<Json, ModelError> {
        if self.text.as_bytes()[self.at..].starts_with(word.as_bytes()) {
            self.at += word.len();
            Ok(value)
        } else {
            Err(self.error("this is not a JSON value"))
        }
    }

    fn value(&mut self, depth: usize) -> Result<Json, ModelError> {
        if depth > MAX_DEPTH {
            return Err(self.error("the values are nested too deeply"));
        }
        self.space();
        match self.peek() {
            Some(b'{') => self.object(depth),
            Some(b'[') => self.list(depth),
            Some(b'"') => Ok(Json::Text(self.string()?)),
            Some(b't') => self.word("true", Json::Bool(true)),
            Some(b'f') => self.word("false", Json::Bool(false)),
            Some(b'n') => self.word("null", Json::Null),
            Some(b'-' | b'0'..=b'9') => self.number(),
            None => Err(self.error("the text ends where a value belongs")),
            Some(_) => Err(self.error("this is not a JSON value")),
        }
    }

    fn object(&mut self, depth: usize) -> Result<Json, ModelError> {
        self.at += 1;
        let mut members: Vec<(String, Json)> = Vec::new();
        let mut names = std::collections::HashSet::new();
        self.space();
        if self.eat(b'}') {
            return Ok(Json::Object(members));
        }
        loop {
            self.space();
            if self.peek() != Some(b'"') {
                return Err(self.error("a member's name belongs here"));
            }
            let name = self.string()?;
            if !names.insert(name.clone()) {
                return Err(self.error(&format!("the member {name:?} appears twice in one object")));
            }
            self.space();
            if !self.eat(b':') {
                return Err(self.error("a colon belongs after a member's name"));
            }
            let value = self.value(depth + 1)?;
            members.push((name, value));
            self.space();
            if self.eat(b'}') {
                return Ok(Json::Object(members));
            }
            if !self.eat(b',') {
                return Err(self.error("a comma or a closing brace belongs here"));
            }
        }
    }

    fn list(&mut self, depth: usize) -> Result<Json, ModelError> {
        self.at += 1;
        let mut items = Vec::new();
        self.space();
        if self.eat(b']') {
            return Ok(Json::List(items, self.at - 1));
        }
        loop {
            items.push(self.value(depth + 1)?);
            self.space();
            if self.eat(b']') {
                return Ok(Json::List(items, self.at - 1));
            }
            if !self.eat(b',') {
                return Err(self.error("a comma or a closing bracket belongs here"));
            }
        }
    }

    fn digits(&mut self) -> Result<(), ModelError> {
        let from = self.at;
        while matches!(self.peek(), Some(b'0'..=b'9')) {
            self.at += 1;
        }
        if self.at == from {
            return Err(self.error("a digit belongs here"));
        }
        Ok(())
    }

    fn number(&mut self) -> Result<Json, ModelError> {
        let from = self.at;
        self.eat(b'-');
        let whole_from = self.at;
        if !self.eat(b'0') {
            self.digits()?;
        } else if matches!(self.peek(), Some(b'0'..=b'9')) {
            return Err(self.error("a number has no leading zero"));
        }
        let whole = &self.text[whole_from..self.at];
        let mut integer = true;
        if self.eat(b'.') {
            integer = false;
            self.digits()?;
        }
        if matches!(self.peek(), Some(b'e' | b'E')) {
            integer = false;
            self.at += 1;
            if !self.eat(b'+') {
                self.eat(b'-');
            }
            self.digits()?;
        }
        let token = &self.text[from..self.at];
        // Compared as digits: rounded to a double, 2^53 + 1 is 2^53.
        if integer && (whole.len(), whole) > (LARGEST_INTEGER.len(), LARGEST_INTEGER) {
            return Err(self.error(&format!(
                "the integer {token} is beyond 2^53 and is not exact as a 64-bit float"
            )));
        }
        match token.parse::<f64>() {
            Ok(x) if x.is_finite() => Ok(Json::Number(x)),
            _ => Err(self.error(&format!("{token} is not finite as a 64-bit float"))),
        }
    }

    fn hex4(&mut self) -> Result<u32, ModelError> {
        let digits = self
            .text
            .as_bytes()
            .get(self.at..self.at + 4)
            .filter(|d| d.iter().all(u8::is_ascii_hexdigit))
            .ok_or_else(|| self.error("four hex digits belong after \\u"))?;
        let v = digits
            .iter()
            .fold(0, |v, &d| v * 16 + (d as char).to_digit(16).unwrap_or(0));
        self.at += 4;
        Ok(v)
    }

    fn string(&mut self) -> Result<String, ModelError> {
        self.at += 1;
        let mut out = String::new();
        loop {
            let from = self.at;
            while !matches!(self.peek(), None | Some(b'"' | b'\\' | 0..=0x1f)) {
                self.at += 1;
            }
            out.push_str(&self.text[from..self.at]);
            match self.peek() {
                Some(b'"') => {
                    self.at += 1;
                    return Ok(out);
                }
                Some(b'\\') => self.at += 1,
                None => return Err(self.error("a string is not closed")),
                Some(_) => return Err(self.error("a control character is not escaped")),
            }
            let escape = self.peek();
            self.at += 1;
            out.push(match escape {
                Some(b'"') => '"',
                Some(b'\\') => '\\',
                Some(b'/') => '/',
                Some(b'b') => '\u{8}',
                Some(b'f') => '\u{c}',
                Some(b'n') => '\n',
                Some(b'r') => '\r',
                Some(b't') => '\t',
                Some(b'u') => {
                    let mut code = self.hex4()?;
                    if (0xd800..0xdc00).contains(&code)
                        && self.text.as_bytes()[self.at..].starts_with(b"\\u")
                    {
                        self.at += 2;
                        let low = self.hex4()?;
                        code = if (0xdc00..0xe000).contains(&low) {
                            0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00)
                        } else {
                            code
                        };
                    }
                    char::from_u32(code)
                        .ok_or_else(|| self.error("half of a surrogate pair stands alone"))?
                }
                _ => return Err(self.error("this escape is not one JSON has")),
            });
        }
    }
}

/// The members of `read` that `known` (the same value after a trip through the
/// typed form) does not hold, each by its path. A `null` in the place of an
/// optional member lands here too: the typed form leaves it out.
pub(crate) fn unknown_members(read: &Value, known: &Value) -> Vec<String> {
    fn walk(read: &Value, known: &Value, at: &str, out: &mut Vec<String>) {
        match (read, known) {
            (Value::Object(a), Value::Object(b)) => {
                for (name, value) in a {
                    let path = if at.is_empty() {
                        name.clone()
                    } else {
                        format!("{at}.{name}")
                    };
                    match b.get(name) {
                        Some(other) => walk(value, other, &path, out),
                        None => out.push(path),
                    }
                }
            }
            (Value::Array(a), Value::Array(b)) => {
                for (i, (x, y)) in a.iter().zip(b).enumerate() {
                    walk(x, y, &format!("{at}[{i}]"), out);
                }
            }
            _ => {}
        }
    }
    let mut out = Vec::new();
    walk(read, known, "", &mut out);
    out
}

/// The major version in a `format` string, `<name>/<major>`.
pub(crate) fn major_version(root: &Json, name: &str) -> Result<u64, ModelError> {
    let Some(Json::Text(format)) = root.get("format") else {
        return Err(ModelError::Version(format!(
            "the text names no format, so it is not a {name} file"
        )));
    };
    format
        .strip_prefix(name)
        .and_then(|rest| rest.strip_prefix('/'))
        .and_then(|major| major.parse().ok())
        .ok_or_else(|| {
            ModelError::Version(format!("the text names the format {format:?}, not {name}"))
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bits(token: &str) -> u64 {
        match Json::parse(token) {
            Ok(Json::Number(x)) => x.to_bits(),
            other => panic!("{token}: {other:?}"),
        }
    }

    #[test]
    fn the_guides_hash_example() {
        let guide = include_str!("../../../docs/article-model.md");
        let blocks: Vec<&str> = guide
            .split("To test an implementation:")
            .nth(1)
            .unwrap()
            .split("```")
            .collect();
        let form = canonical_form(blocks[1].trim()).unwrap();
        assert_eq!(std::str::from_utf8(&form).unwrap(), blocks[3].trim());
        assert_eq!(
            sha256(&form),
            "sha256:f7464feab0cf8051b8a0a6639a1964529353d6a8504369c96acc129e866ecc77"
        );
    }

    /// Decimals a fast parser (a truncated significand times a rounded power of
    /// ten) reads one unit in the last place away. The bits are the nearest
    /// double, ties to even, worked out in exact rational arithmetic.
    #[test]
    fn hard_decimals_are_read_to_the_nearest_double() {
        for (token, want) in HARD {
            assert_eq!(bits(token), *want, "{token}");
        }
        // The naive route really is wrong on some of them, so the table tests
        // something.
        let naive = |t: &str| {
            let (digits, exponent) = t.split_once('e').unwrap();
            let e: i32 = exponent.parse().unwrap();
            let point = digits.find('.').map_or(0, |p| digits.len() - p - 1) as i32;
            let m: f64 = digits.replace('.', "").parse::<u64>().unwrap() as f64;
            let e = e - point;
            if e < 0 {
                m / 10f64.powi(-e)
            } else {
                m * 10f64.powi(e)
            }
        };
        let wrong = HARD
            .iter()
            .filter(|(t, want)| t.contains('e') && t.len() < 26 && naive(t).to_bits() != *want)
            .count();
        assert!(wrong >= 3, "only {wrong} of the decimals are hard");
    }

    const HARD: &[(&str, u64)] = &[
        ("86386796184632736e-37", 0x3bc465c2ec5c31d9),
        ("17472842155438677e-20", 0x3f26e6e9b6676be1),
        ("11889954184831833e-13", 0x409293fb4efb9c6d),
        ("50277655299069548e-17", 0x3fe016beda894cfd),
        ("66123831299249477e-20", 0x3f45aade76eee0c2),
        ("29998489025584712e39", 0x4b73932e71f73bc5),
        ("74107577865231947e-24", 0x3e73e4a24c0f26fc),
        ("55201924987807581e-15", 0x404b99d8ad91707b),
        ("2.2250738585072011e-308", 0x000fffffffffffff),
        ("5e-324", 0x0000000000000001),
        ("9007199254740993.0", 0x4340000000000000),
        (
            "0.500000000000000166533453693773481063544750213623046875",
            0x3fe0000000000002,
        ),
        ("3.518437208883201171875e13", 0x42c0000000000002),
        (
            "1.00000000000000011102230246251565404236316680908203125",
            0x3ff0000000000000,
        ),
        (
            "1.00000000000000011102230246251565404236316680908203124",
            0x3ff0000000000000,
        ),
        (
            "1.00000000000000011102230246251565404236316680908203126",
            0x3ff0000000000001,
        ),
        ("8.988465674311579539e307", 0x7fe0000000000000),
        ("0.000244140625", 0x3f30000000000000),
        ("7.3177701707893310e15", 0x4339ff792393edd3),
    ];

    #[test]
    fn the_spelling_of_a_number_does_not_matter() {
        let form = |t: &str| canonical_form(t).unwrap();
        assert_eq!(form("5"), form("5.0"));
        assert_eq!(form("5"), form("0.5e1"));
        assert_eq!(form("-0.0"), form("0"));
        assert_eq!(form("-0"), form("0"));
        assert_eq!(form(r#""\u00e9\/""#), form("\"\u{e9}/\""));
        assert_eq!(form(r#""\ud83d\ude00""#), form("\"\u{1f600}\""));
        assert_eq!(form("\"\\u001f\u{7f}\""), b"\"\\u001f\x7f\"");
        assert_ne!(form("0.1"), form("0.10000000000000002"));
    }

    #[test]
    fn members_sort_by_code_point() {
        // UTF-16 order would put the emoji (a surrogate pair) before U+FFFD.
        let form = canonical_form("{\"\u{1f600}\":1,\"\u{fffd}\":2,\"b\":3,\"B\":4}").unwrap();
        let text = String::from_utf8(form).unwrap();
        let at = |c: char| text.find(c).unwrap();
        assert!(at('B') < at('b') && at('b') < at('\u{fffd}') && at('\u{fffd}') < at('\u{1f600}'));
    }

    #[test]
    fn what_has_no_canonical_form_is_refused() {
        for (text, what) in [
            ("NaN", "not a JSON value"),
            ("-Infinity", "digit"),
            ("1e999", "not finite"),
            ("9007199254740993", "beyond 2^53"),
            ("-9007199254740993", "beyond 2^53"),
            (r#"{"a": 1, "a": 1}"#, "appears twice"),
            (r#"{"a": 1, "\u0061": 1}"#, "appears twice"),
            ("\u{feff}{}", "not a JSON value"),
            ("{} {}", "more text"),
            ("[1,]", "not a JSON value"),
            ("01", "leading zero"),
            ("1.", "digit"),
            ("\"a\nb\"", "control character"),
            (r#""\ud800""#, "surrogate"),
            (r#""\udc00""#, "surrogate"),
            (r#""\ud800A""#, "surrogate"),
            ("", "ends"),
        ] {
            let error = Json::parse(text).unwrap_err().to_string();
            assert!(error.contains(what), "{text:?}: {error}");
        }
        assert!(Json::parse("9007199254740992").is_ok());
        assert!(Json::parse(&"[".repeat(5000)).is_err());
    }
}
