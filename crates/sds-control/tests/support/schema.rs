//! A checker for `schema/protocol.schema.json`: the JSON Schema 2020-12 keywords the
//! protocol schema uses, and nothing else. A keyword it does not implement fails the
//! check loudly rather than passing silently, so a schema that grows a keyword
//! cannot make these tests vacuous. `pattern` is checked for the few patterns the
//! schema uses, matched by hand; a new pattern fails loudly too.

use serde_json::Value;
use std::path::PathBuf;

pub struct Schema {
    root: Value,
}

const ANNOTATIONS: &[&str] = &["$schema", "$id", "$defs", "title", "description", "default"];

impl Schema {
    pub fn load() -> Schema {
        let path =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/protocol.schema.json");
        let text = std::fs::read_to_string(&path).expect("the protocol schema exists");
        Schema {
            root: serde_json::from_str(&text).expect("the schema is JSON"),
        }
    }

    /// Check `instance` against the whole-message schema (`None`) or one definition.
    pub fn check(&self, instance: &Value, def: Option<&str>) -> Result<(), Vec<String>> {
        let schema = match def {
            None => self.root.clone(),
            Some(d) => self.root["$defs"][d].clone(),
        };
        assert!(!schema.is_null(), "no schema definition {def:?}");
        let mut errors = Vec::new();
        self.walk(&schema, instance, "$", &mut errors);
        if errors.is_empty() {
            Ok(())
        } else {
            Err(errors)
        }
    }

    /// Panic with the findings when `instance` does not validate.
    pub fn assert_valid(&self, instance: &Value, def: Option<&str>) {
        if let Err(e) = self.check(instance, def) {
            panic!(
                "{} does not validate: {}\n{}",
                def.unwrap_or("message"),
                e.join("; "),
                serde_json::to_string(instance).unwrap_or_default()
            );
        }
    }

    fn resolve<'a>(&'a self, r: &str) -> &'a Value {
        let name = r
            .strip_prefix("#/$defs/")
            .unwrap_or_else(|| panic!("unsupported $ref {r}"));
        let v = &self.root["$defs"][name];
        assert!(!v.is_null(), "no definition {name}");
        v
    }

    fn ok(&self, schema: &Value, instance: &Value) -> bool {
        let mut e = Vec::new();
        self.walk(schema, instance, "$", &mut e);
        e.is_empty()
    }

    fn walk(&self, schema: &Value, inst: &Value, path: &str, errs: &mut Vec<String>) {
        let s = match schema {
            Value::Bool(true) => return,
            Value::Bool(false) => {
                errs.push(format!("{path}: no value is allowed here"));
                return;
            }
            Value::Object(s) => s,
            other => panic!("schema at {path} is not an object: {other}"),
        };
        for (k, v) in s {
            match k.as_str() {
                "$ref" => self.walk(self.resolve(v.as_str().unwrap()), inst, path, errs),
                "type" => {
                    let types: Vec<&str> = match v {
                        Value::String(t) => vec![t.as_str()],
                        Value::Array(a) => a.iter().map(|t| t.as_str().unwrap()).collect(),
                        _ => panic!("bad type at {path}"),
                    };
                    if !types.iter().any(|t| is_type(inst, t)) {
                        errs.push(format!("{path}: {inst} is not {types:?}"));
                    }
                }
                "enum" => {
                    if !v.as_array().unwrap().iter().any(|e| same(e, inst)) {
                        errs.push(format!("{path}: {inst} is not one of {v}"));
                    }
                }
                "const" => {
                    if !same(v, inst) {
                        errs.push(format!("{path}: {inst} is not {v}"));
                    }
                }
                "properties" => {
                    if let Value::Object(o) = inst {
                        for (name, sub) in v.as_object().unwrap() {
                            if let Some(x) = o.get(name) {
                                self.walk(sub, x, &format!("{path}.{name}"), errs);
                            }
                        }
                    }
                }
                "required" => {
                    if let Value::Object(o) = inst {
                        for name in v.as_array().unwrap() {
                            let name = name.as_str().unwrap();
                            if !o.contains_key(name) {
                                errs.push(format!("{path}: missing {name}"));
                            }
                        }
                    }
                }
                "additionalProperties" => {
                    if let Value::Object(o) = inst {
                        let known = s.get("properties").and_then(Value::as_object);
                        for (name, x) in o {
                            if known.is_some_and(|k| k.contains_key(name)) {
                                continue;
                            }
                            self.walk(v, x, &format!("{path}.{name}"), errs);
                        }
                    }
                }
                "items" => {
                    if let Value::Array(a) = inst {
                        let skip = s
                            .get("prefixItems")
                            .and_then(Value::as_array)
                            .map_or(0, Vec::len);
                        for (i, x) in a.iter().enumerate().skip(skip) {
                            self.walk(v, x, &format!("{path}[{i}]"), errs);
                        }
                    }
                }
                "prefixItems" => {
                    if let Value::Array(a) = inst {
                        for (i, (sub, x)) in v.as_array().unwrap().iter().zip(a).enumerate() {
                            self.walk(sub, x, &format!("{path}[{i}]"), errs);
                        }
                    }
                }
                "minItems" => {
                    if let Value::Array(a) = inst {
                        if (a.len() as u64) < v.as_u64().unwrap() {
                            errs.push(format!("{path}: fewer than {v} items"));
                        }
                    }
                }
                "maxItems" => {
                    if let Value::Array(a) = inst {
                        if (a.len() as u64) > v.as_u64().unwrap() {
                            errs.push(format!("{path}: more than {v} items"));
                        }
                    }
                }
                "maxLength" => {
                    if let Value::String(t) = inst {
                        if (t.chars().count() as u64) > v.as_u64().unwrap() {
                            errs.push(format!("{path}: longer than {v}"));
                        }
                    }
                }
                "maximum" => {
                    if let Some(x) = inst.as_f64() {
                        if x > v.as_f64().unwrap() {
                            errs.push(format!("{path}: {x} above {v}"));
                        }
                    }
                }
                "minLength" => {
                    if let Value::String(t) = inst {
                        if (t.chars().count() as u64) < v.as_u64().unwrap() {
                            errs.push(format!("{path}: shorter than {v}"));
                        }
                    }
                }
                "minimum" => {
                    if let Some(x) = inst.as_f64() {
                        if x < v.as_f64().unwrap() {
                            errs.push(format!("{path}: {x} below {v}"));
                        }
                    }
                }
                "exclusiveMinimum" => {
                    if let Some(x) = inst.as_f64() {
                        if x <= v.as_f64().unwrap() {
                            errs.push(format!("{path}: {x} not above {v}"));
                        }
                    }
                }
                "exclusiveMaximum" => {
                    if let Some(x) = inst.as_f64() {
                        if x >= v.as_f64().unwrap() {
                            errs.push(format!("{path}: {x} not below {v}"));
                        }
                    }
                }
                "minProperties" => {
                    if let Value::Object(o) = inst {
                        if (o.len() as u64) < v.as_u64().unwrap() {
                            errs.push(format!("{path}: fewer than {v} members"));
                        }
                    }
                }
                "maxProperties" => {
                    if let Value::Object(o) = inst {
                        if (o.len() as u64) > v.as_u64().unwrap() {
                            errs.push(format!("{path}: more than {v} members"));
                        }
                    }
                }
                "not" => {
                    if self.ok(v, inst) {
                        errs.push(format!("{path}: matches what it must not"));
                    }
                }
                "anyOf" => {
                    if !v.as_array().unwrap().iter().any(|sub| self.ok(sub, inst)) {
                        errs.push(format!("{path}: no choice of anyOf matches"));
                    }
                }
                "multipleOf" => {
                    if let Some(x) = inst.as_f64() {
                        let m = v.as_f64().unwrap();
                        if (x / m).fract() != 0.0 {
                            errs.push(format!("{path}: {x} not a multiple of {m}"));
                        }
                    }
                }
                "oneOf" => {
                    let n = v
                        .as_array()
                        .unwrap()
                        .iter()
                        .filter(|sub| self.ok(sub, inst))
                        .count();
                    if n != 1 {
                        errs.push(format!("{path}: {n} of oneOf match, not exactly 1"));
                    }
                }
                "allOf" => {
                    for sub in v.as_array().unwrap() {
                        self.walk(sub, inst, path, errs);
                    }
                }
                "if" => {
                    let branch = if self.ok(v, inst) { "then" } else { "else" };
                    if let Some(sub) = s.get(branch) {
                        self.walk(sub, inst, path, errs);
                    }
                }
                "then" | "else" => {}
                "pattern" => {
                    if let Some(text) = inst.as_str() {
                        if !pattern_matches(v.as_str().unwrap(), text) {
                            errs.push(format!("{path}: {text:?} does not match {v}"));
                        }
                    }
                }
                k if ANNOTATIONS.contains(&k) => {}
                other => panic!("the schema checker does not implement \"{other}\" (at {path})"),
            }
        }
    }
}

fn is_type(v: &Value, t: &str) -> bool {
    match t {
        "object" => v.is_object(),
        "array" => v.is_array(),
        "string" => v.is_string(),
        "boolean" => v.is_boolean(),
        "null" => v.is_null(),
        "number" => v.is_number(),
        "integer" => v.as_f64().is_some_and(|x| x.fract() == 0.0),
        other => panic!("unknown type {other}"),
    }
}

/// JSON equality with numbers compared by value.
fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64() == y.as_f64(),
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q))
        }
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| same(v, w)))
        }
        _ => a == b,
    }
}

/// The patterns the protocol schema uses, matched by hand (no regular-expression
/// engine here). Any other pattern fails loudly.
fn pattern_matches(pattern: &str, text: &str) -> bool {
    let word = |p: &str| {
        !p.is_empty()
            && p.bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
    };
    match pattern {
        "^[0-9a-f]{64}$" => {
            text.len() == 64
                && text
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        }
        "^[a-z][a-z0-9_]*$" => {
            text.bytes().next().is_some_and(|c| c.is_ascii_lowercase()) && word(text)
        }
        "^[a-z0-9_]+(\\.[a-z0-9_]+)+$" => {
            let parts: Vec<&str> = text.split('.').collect();
            parts.len() >= 2 && parts.iter().all(|p| word(p))
        }
        "\\S" => text.chars().any(|c| !c.is_whitespace()),
        "^[0-9a-fA-F]{64}$" => text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit()),
        "^sha256:[0-9a-f]{64}$" => text.strip_prefix("sha256:").is_some_and(|h| {
            h.len() == 64
                && h.bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        }),
        "^#[0-9a-f]{6}$" => {
            text.len() == 7
                && text.starts_with('#')
                && text[1..]
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        }
        "^[A-Za-z0-9_-]+$" => {
            !text.is_empty()
                && text
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        }
        "^[XYZ][+-]$" | "^[XYZxyz][+-]$" => {
            let b = text.as_bytes();
            let axes: &[u8] = if pattern.contains("xyz") {
                b"XYZxyz"
            } else {
                b"XYZ"
            };
            b.len() == 2 && axes.contains(&b[0]) && (b[1] == b'+' || b[1] == b'-')
        }
        "^(full|rotating|decimated:[1-9][0-9]*)$" => {
            text == "full"
                || text == "rotating"
                || text.strip_prefix("decimated:").is_some_and(|n| {
                    n.bytes().next().is_some_and(|c| (b'1'..=b'9').contains(&c))
                        && n.bytes().all(|c| c.is_ascii_digit())
                })
        }
        "^[a-z][a-z_]*\\.[a-z][a-z_]*$" => {
            let lower = |p: &str| {
                p.bytes().next().is_some_and(|c| c.is_ascii_lowercase())
                    && p.bytes().all(|c| c.is_ascii_lowercase() || c == b'_')
            };
            matches!(text.split_once('.'), Some((a, b)) if lower(a) && lower(b))
        }
        "^(objects:[a-z][a-z0-9_]*(\\|[a-z][a-z0-9_]*)*|verb:[a-z][a-z0-9_]*)$" => {
            let name =
                |p: &str| p.bytes().next().is_some_and(|c| c.is_ascii_lowercase()) && word(p);
            if let Some(list) = text.strip_prefix("objects:") {
                list.split('|').all(name)
            } else {
                text.strip_prefix("verb:").is_some_and(name)
            }
        }
        "^[0-9]{1,3}([.][0-9]{1,3}){3}(:[0-9]{1,5})?$" => {
            let digits = |p: &str, most: usize| {
                (1..=most).contains(&p.len()) && p.bytes().all(|b| b.is_ascii_digit())
            };
            let (ip, port) = text.split_once(':').unwrap_or((text, "0"));
            ip.split('.').count() == 4 && ip.split('.').all(|p| digits(p, 3)) && digits(port, 5)
        }
        other => panic!("the schema checker does not implement the pattern {other}"),
    }
}
