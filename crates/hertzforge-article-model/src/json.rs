//! The JSON text of a header: parsed to exact numbers, and its canonical form.
//!
//! A model is named by a hash over its parsed header, so the hash is only as good
//! as the parser's last bit. `serde_json` reads a decimal to the nearest double
//! only with a feature that would change every crate of the workspace, so this
//! module reads the text itself: a small strict parser that takes each number
//! through `str::parse::<f64>`, which is correctly rounded. It also refuses what
//! the format refuses and `serde_json` lets through: a name twice in one object.

use crate::ModelError;
use serde::{de::DeserializeOwned, Serialize};
use serde_json::{Map, Number, Value};
use sha2::{Digest, Sha256};

/// The most objects and lists that may be inside one another, the outermost counted, so a
/// hostile file cannot exhaust the stack.
const MAX_DEPTH: usize = 128;

/// 2^53: a number this large or larger is refused, since not every whole number
/// there has a double of its own.
const TOO_LARGE: f64 = 9_007_199_254_740_992.0;

/// A parsed JSON value. Members keep the order they were written in.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum Json {
    Null,
    Bool(bool),
    /// The nearest double, and whether it was written as an integer: with no
    /// decimal point and no exponent.
    Number(f64, bool),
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

    /// The same value for `serde`. A number written as a decimal stays one, so a
    /// member whose type is integer refuses `5.0`.
    pub(crate) fn to_value(&self) -> Value {
        match self {
            Json::Null => Value::Null,
            Json::Bool(b) => Value::Bool(*b),
            Json::Number(x, true) => Value::Number(Number::from(*x as i64)),
            Json::Number(x, false) => Number::from_f64(*x).map_or(Value::Null, Value::Number),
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
            Json::Number(x, _) => {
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

    /// The hash a ledger names a setup by: over its members `channels` and
    /// `station`, and no other.
    pub(crate) fn setup_hash(&self) -> String {
        let named = ["channels", "station"];
        let kept = named
            .iter()
            .filter_map(|n| Some(((*n).into(), self.get(n)?.clone())));
        let mut form = Vec::new();
        Json::Object(kept.collect()).canonical(&mut form);
        sha256(&form)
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

    /// A value with `depth` objects and lists around it.
    fn value(&mut self, depth: usize) -> Result<Json, ModelError> {
        self.space();
        match self.peek() {
            Some(b'{' | b'[') if depth == MAX_DEPTH => {
                Err(self.error(&format!("the values are nested more than {MAX_DEPTH} deep")))
            }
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
        if !self.eat(b'0') {
            self.digits()?;
        } else if matches!(self.peek(), Some(b'0'..=b'9')) {
            return Err(self.error("a number has no leading zero"));
        }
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
        match token.parse::<f64>() {
            Ok(x) if x.is_finite() && x.abs() < TOO_LARGE => Ok(Json::Number(x, integer)),
            Ok(x) if x.is_finite() => Err(self.error(&format!(
                "{token} is 2^53 or more in size, where not every whole number is exact"
            ))),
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

/// A text's value as the type `T`, and the members of it `T` does not know.
pub(crate) fn typed<T: Serialize + DeserializeOwned>(
    root: &Json,
    what: &str,
) -> Result<(T, Vec<String>), ModelError> {
    let rule = |e: serde_json::Error| ModelError::Rule(format!("{what}: {e}"));
    let value = root.to_value();
    let read: T = match serde_json::from_value(value.clone()) {
        Ok(read) => read,
        Err(e) => {
            // serde says what is wrong and not where; for the mistake that is
            // hardest to see in the text, say where.
            let at = decimals_for_integers::<T>(&value);
            return Err(match at.first() {
                Some(at) => ModelError::Rule(format!(
                    "{what}: {at} is an integer and is written as a decimal"
                )),
                None => rule(e),
            });
        }
    };
    let known = serde_json::to_value(&read).map_err(rule)?;
    if let Some(at) = list_for_object(&value, &known, "") {
        return Err(ModelError::Rule(format!(
            "{what}: {at} is a list where an object belongs"
        )));
    }
    let (unknown, nulls) = unknown_members(&value, &known);
    if !nulls.is_empty() && null_in_known::<T>(&value, &known) {
        return Err(ModelError::Rule(format!(
            "{what}: {} is null where it should be left out",
            nulls.join(" or ")
        )));
    }
    Ok((read, unknown))
}

/// Whether a member that `T` has is null in `read`, which serde takes for one left out. A member
/// that `T` does not have takes any value in the null's place, and no member takes both of these.
fn null_in_known<T: DeserializeOwned>(read: &Value, known: &Value) -> bool {
    fn filled(read: &Value, known: &Value, with: &Value) -> Value {
        match (read, known) {
            (Value::Object(a), Value::Object(b)) => {
                let member = |(name, value): (&String, &Value)| {
                    let value = match b.get(name) {
                        Some(other) => filled(value, other, with),
                        None if value.is_null() => with.clone(),
                        None => value.clone(),
                    };
                    (name.clone(), value)
                };
                Value::Object(a.iter().map(member).collect())
            }
            (Value::Array(a), Value::Array(b)) => {
                a.iter().zip(b).map(|(x, y)| filled(x, y, with)).collect()
            }
            _ => read.clone(),
        }
    }
    let with = [Value::Bool(true), Value::String(String::new())];
    let mut tries = with.iter().map(|with| filled(read, known, with));
    tries.any(|value| serde_json::from_value::<T>(value).is_err())
}

/// The first place where `read` has a list and `known`, the same value after a trip through the
/// typed form, an object: serde fills a type from the list of its members' values.
fn list_for_object(read: &Value, known: &Value, at: &str) -> Option<String> {
    match (read, known) {
        (Value::Array(_), Value::Object(_)) => Some(at.trim_start_matches('.').into()),
        (Value::Array(a), Value::Array(b)) => {
            let mut pairs = a.iter().zip(b).enumerate();
            pairs.find_map(|(i, (x, y))| list_for_object(x, y, &format!("{at}[{i}]")))
        }
        (Value::Object(a), Value::Object(b)) => a
            .iter()
            .find_map(|(name, x)| list_for_object(x, b.get(name)?, &format!("{at}.{name}"))),
        _ => None,
    }
}

/// The members that `T` holds as integers and the text writes as whole decimals.
fn decimals_for_integers<T: Serialize + DeserializeOwned>(value: &Value) -> Vec<String> {
    fn whole(value: &Value) -> Value {
        match value {
            Value::Number(n) => match n.as_f64() {
                Some(x) if x.fract() == 0.0 => (x as i64).into(),
                _ => value.clone(),
            },
            Value::Array(a) => a.iter().map(whole).collect(),
            Value::Object(o) => o.iter().map(|(k, v)| (k.clone(), whole(v))).collect(),
            _ => value.clone(),
        }
    }
    fn walk(read: &Value, known: &Value, at: &str, out: &mut Vec<String>) {
        match (read, known) {
            (Value::Object(a), Value::Object(b)) => {
                for (name, value) in a {
                    // A law's parameters are of any type.
                    if let Some(other) = b.get(name).filter(|_| name != "params") {
                        walk(value, other, &format!("{at}.{name}"), out);
                    }
                }
            }
            (Value::Array(a), Value::Array(b)) => {
                for (i, (x, y)) in a.iter().zip(b).enumerate() {
                    walk(x, y, &format!("{at}[{i}]"), out);
                }
            }
            (Value::Number(a), Value::Number(b)) if a.is_f64() && !b.is_f64() => {
                out.push(at.trim_start_matches('.').into());
            }
            _ => {}
        }
    }
    let mut out = Vec::new();
    let known = serde_json::from_value::<T>(whole(value)).and_then(|t| serde_json::to_value(&t));
    if let Ok(known) = known {
        walk(value, &known, "", &mut out);
    }
    out
}

/// The members of `read` that `known` (the same value after a trip through the
/// typed form) does not hold, each by its path, and the ones of them that are
/// null. A `null` in the place of an optional member lands here too: the typed
/// form leaves it out.
fn unknown_members(read: &Value, known: &Value) -> (Vec<String>, Vec<String>) {
    fn walk(read: &Value, known: &Value, at: &str, out: &mut (Vec<String>, Vec<String>)) {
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
                        None => {
                            if value.is_null() {
                                out.1.push(path.clone());
                            }
                            out.0.push(path);
                        }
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
    let mut out = (Vec::new(), Vec::new());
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
            Ok(Json::Number(x, _)) => x.to_bits(),
            other => panic!("{token}: {other:?}"),
        }
    }

    #[test]
    fn the_guides_hash_example() {
        let text = r#"{"b": [1, 0.1, -0.0, 1e-7, null, true], "a": {"é": "line\n\"q\" \\ /"}}"#;
        let want = concat!(
            r#"{"a":{"é":"line\n\"q\" \\ /"},"b":[#3ff0000000000000,#3fb999999999999a,"#,
            "#0000000000000000,#3e7ad7f29abcaf48,null,true]}"
        );
        let form = canonical_form(text).unwrap();
        assert_eq!(String::from_utf8(form.clone()).unwrap(), want);
        assert_eq!(
            sha256(&form),
            "sha256:f7464feab0cf8051b8a0a6639a1964529353d6a8504369c96acc129e866ecc77"
        );
    }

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
        ("74107577865231947e-24", 0x3e73e4a24c0f26fc),
        ("55201924987807581e-15", 0x404b99d8ad91707b),
        ("2.2250738585072011e-308", 0x000fffffffffffff),
        ("5e-324", 0x0000000000000001),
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
            ("9007199254740993", "2^53 or more"),
            ("-9007199254740992.0", "2^53 or more"),
            ("1e300", "2^53 or more"),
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
        assert!(Json::parse("9007199254740991").is_ok());
        assert!(Json::parse(&"[".repeat(5000)).is_err());
        // The outermost list counts, and what is in the innermost does not.
        let nested = |deep| format!("{}1{}", "[".repeat(deep), "]".repeat(deep));
        assert!(Json::parse(&nested(MAX_DEPTH)).is_ok());
        for text in [
            nested(MAX_DEPTH + 1),
            nested(MAX_DEPTH + 1).replace('1', ""),
        ] {
            let error = Json::parse(&text).unwrap_err().to_string();
            assert!(error.contains("nested more than 128 deep"), "{error}");
        }
    }

    #[test]
    fn every_listed_vector_has_its_form_and_hash() {
        let file = include_str!("../../../schema/golden/canonical_json.json");
        let file: Value = serde_json::from_str(file).unwrap();
        let vectors = file["vectors"].as_array().unwrap();
        let refused = file["refused"].as_array().unwrap();
        assert!(vectors.len() >= 5 && refused.len() >= 9);
        for v in vectors {
            let text = v["json"].as_str().unwrap();
            let form = canonical_form(text).unwrap();
            assert_eq!(form, v["canonical"].as_str().unwrap().as_bytes(), "{text}");
            let hash = format!("sha256:{}", v["sha256"].as_str().unwrap());
            assert_eq!(sha256(&form), hash, "{text}");
        }
        for v in refused {
            let text = v["json"].as_str().unwrap();
            assert!(canonical_form(text).is_err(), "{}: {text}", v["why"]);
        }
    }
}
