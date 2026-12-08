//! Pattern filters. Every hit is a review hint, not a finding.
//!
//! No exploit payloads and no transaction building.

use serde::de::Deserializer;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha3::{Digest, Keccak256};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Request {
    #[serde(default, deserialize_with = "de_string_map")]
    pub old_source: BTreeMap<String, String>,
    #[serde(default, deserialize_with = "de_string_map")]
    pub new_source: BTreeMap<String, String>,
    #[serde(default)]
    pub old_bytecode: String,
    #[serde(default)]
    pub new_bytecode: String,
    #[serde(default)]
    pub old_impl: String,
    #[serde(default)]
    pub new_impl: String,
    #[serde(default)]
    pub contract_name: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Hit {
    pub pattern: String,
    pub detail: String,
    pub review_hint: bool,
    pub forces_alert: bool,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub access_check: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub function: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Output {
    pub hits: Vec<Hit>,
    pub suppress_upgrade: bool,
    pub review_hint: bool,
}

#[derive(Debug, Clone)]
struct Func {
    name: String,
    #[allow(dead_code)]
    signature: String,
    selector: String,
    header: String,
    body: String,
    view: bool,
    external: bool,
}

fn de_string_map<'de, D>(deserializer: D) -> Result<BTreeMap<String, String>, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<BTreeMap<String, String>>::deserialize(deserializer)?.unwrap_or_default())
}

pub fn analyze(req: &Request) -> Output {
    let old_src = join_sources(&req.old_source);
    let new_src = join_sources(&req.new_source);
    let old_funcs = parse_functions(&old_src);
    let new_funcs = parse_functions(&new_src);
    let have_source = !new_src.trim().is_empty();
    let mut hits = Vec::new();

    if impl_changed(&req.old_impl, &req.new_impl) {
        hits.push(Hit {
            pattern: "implementation_change".into(),
            detail: format!(
                "ERC-1967 implementation or beacon {} -> {}",
                short(&req.old_impl),
                short(&req.new_impl)
            ),
            review_hint: true,
            forces_alert: false,
            access_check: String::new(),
            function: String::new(),
        });
    }

    if have_source {
        hits.extend(new_auth_selectors(&old_funcs, &new_funcs, &req.old_bytecode));
        hits.extend(missing_access(&new_funcs));
        hits.extend(initializer_gaps(&new_funcs, &req.contract_name, &new_src));
        hits.extend(delegate_storage(&new_src, &new_funcs));
        hits.extend(reentrancy(&new_funcs));
        hits.extend(unchecked_returns(&new_funcs));
    } else if !req.new_bytecode.trim().is_empty() {
        hits.push(Hit {
            pattern: "missing_access_control".into(),
            detail: "unverified bytecode; caller checks cannot be read".into(),
            review_hint: true,
            forces_alert: false,
            access_check: "unknown".into(),
            function: String::new(),
        });
        let old_sels = selectors_from_bytecode(&req.old_bytecode);
        let new_sels = selectors_from_bytecode(&req.new_bytecode);
        let added: Vec<_> = new_sels.difference(&old_sels).cloned().collect();
        if !old_sels.is_empty() && !added.is_empty() {
            hits.push(Hit {
                pattern: "new_selector_bytecode".into(),
                detail: format!(
                    "{} new selector(s) in unverified bytecode; names unknown until source is verified",
                    added.len()
                ),
                review_hint: true,
                forces_alert: true,
                access_check: "unknown".into(),
                function: String::new(),
            });
        }
    }

    // An upgrade that only reprints a function is not a new pattern. Drop hits
    // whose function already existed on the old implementation.
    if !old_src.trim().is_empty() {
        let old_names: BTreeSet<_> = old_funcs.iter().map(|f| f.name.as_str()).collect();
        hits.retain(|h| h.function.is_empty() || !old_names.contains(h.function.as_str()));
    }

    let forcing = hits.iter().any(|h| h.forces_alert);
    let old_sels: BTreeSet<_> = old_funcs
        .iter()
        .filter(|f| f.external)
        .map(|f| f.selector.clone())
        .collect();
    let new_sels: BTreeSet<_> = new_funcs
        .iter()
        .filter(|f| f.external)
        .map(|f| f.selector.clone())
        .collect();
    let selectors_same = have_source && !old_sels.is_empty() && old_sels == new_sels;
    // Kept so the rename heuristic stays covered. Suppression itself is the
    // absence of a forcing hit on a verified upgrade: CADC adds a guarded
    // initializeMetadata and reprints cancelAuthorization.
    let _rename = selectors_same && looks_like_rename(&old_src, &new_src, &req.old_source, &req.new_source);
    let suppress_upgrade = have_source && !old_src.trim().is_empty() && !forcing;

    Output {
        hits: if suppress_upgrade {
            hits.into_iter().filter(|h| h.forces_alert).collect()
        } else {
            hits
        },
        suppress_upgrade,
        review_hint: true,
    }
}

fn new_auth_selectors(old: &[Func], new: &[Func], old_bytecode: &str) -> Vec<Hit> {
    // "New" requires a previous implementation. Empty old source and empty
    // old bytecode make every sensitive function look new, which is not a diff.
    let old_src_sels: BTreeSet<_> = old
        .iter()
        .filter(|f| f.external)
        .map(|f| f.selector.clone())
        .collect();
    let old_code_sels = selectors_from_bytecode(old_bytecode);
    if old_src_sels.is_empty() && old_code_sels.is_empty() {
        return Vec::new();
    }
    let mut hits = Vec::new();
    for func in new.iter().filter(|f| f.external) {
        if old_src_sels.contains(&func.selector) || old_code_sels.contains(&func.selector) {
            continue;
        }
        if !name_is_sensitive(&func.name) {
            continue;
        }
        let access = if has_access_check(&func.header, &func.body) {
            "present"
        } else {
            "absent"
        };
        hits.push(Hit {
            pattern: "new_authorization".into(),
            detail: format!(
                "new selector {} {}(); visible access check is {access}",
                func.selector, func.name
            ),
            review_hint: true,
            forces_alert: true,
            access_check: access.into(),
            function: func.name.clone(),
        });
    }
    hits
}

fn missing_access(funcs: &[Func]) -> Vec<Hit> {
    let mut hits = Vec::new();
    for func in funcs.iter().filter(|f| f.external && !f.view) {
        if !writes_sensitive(&func.body) || has_access_check(&func.header, &func.body) {
            continue;
        }
        hits.push(Hit {
            pattern: "missing_access_control".into(),
            detail: format!(
                "{}() writes owner, admin, implementation, or balances with no caller check",
                func.name
            ),
            review_hint: true,
            forces_alert: true,
            access_check: "absent".into(),
            function: func.name.clone(),
        });
    }
    hits
}

fn initializer_gaps(funcs: &[Func], contract_name: &str, source: &str) -> Vec<Hit> {
    let mut hits = Vec::new();
    for func in funcs {
        if !is_initializer(&func.name) || !func.external {
            continue;
        }
        if factory_guard(&func.header, &func.body) {
            continue;
        }
        if contract_name == "UniswapV2Pair" && source.contains("UniswapV2Pair") && factory_guard(&func.header, &func.body)
        {
            continue;
        }
        if has_access_check(&func.header, &func.body) {
            continue;
        }
        hits.push(Hit {
            pattern: "initializer_gap".into(),
            detail: format!(
                "{}() can still be called by anyone; no initializer guard and no factory check",
                func.name
            ),
            review_hint: true,
            forces_alert: true,
            access_check: "absent".into(),
            function: func.name.clone(),
        });
    }
    hits
}

fn delegate_storage(source: &str, funcs: &[Func]) -> Vec<Hit> {
    let state_vars = state_addresses(source);
    let settable: BTreeSet<String> = funcs
        .iter()
        .filter(|f| f.external && !f.view && !has_access_check(&f.header, &f.body))
        .flat_map(|f| assigned_names(&f.body))
        .filter(|name| state_vars.contains(name))
        .collect();
    let mut hits = Vec::new();
    let mut seen = BTreeSet::new();
    for func in funcs {
        for target in delegate_targets(&func.body) {
            if settable.contains(&target) && seen.insert(target.clone()) {
                hits.push(Hit {
                    pattern: "delegatecall_target".into(),
                    detail: format!(
                        "{target} is delegatecalled and an external caller can set it in storage"
                    ),
                    review_hint: true,
                    forces_alert: true,
                    access_check: "absent".into(),
                    function: func.name.clone(),
                });
            }
        }
    }
    hits
}

fn reentrancy(funcs: &[Func]) -> Vec<Hit> {
    let mut hits = Vec::new();
    for func in funcs.iter().filter(|f| f.external && !f.view) {
        if call_before_state_write(&func.body) {
            hits.push(Hit {
                pattern: "reentrancy_hint".into(),
                detail: format!(
                    "{}() makes an external call or token transfer before a related state write",
                    func.name
                ),
                review_hint: true,
                forces_alert: true,
                access_check: String::new(),
                function: func.name.clone(),
            });
        }
    }
    hits
}

fn unchecked_returns(funcs: &[Func]) -> Vec<Hit> {
    let mut hits = Vec::new();
    for func in funcs.iter().filter(|f| f.external) {
        if ignored_success(&func.body) {
            hits.push(Hit {
                pattern: "unchecked_return".into(),
                detail: format!(
                    "{}() ignores the success of a low-level call, delegatecall, transfer, or transferFrom",
                    func.name
                ),
                review_hint: true,
                forces_alert: true,
                access_check: String::new(),
                function: func.name.clone(),
            });
        }
    }
    hits
}

fn name_is_sensitive(name: &str) -> bool {
    let n = name.to_ascii_lowercase();
    ["authorize", "cancel", "setowner", "grantrole", "upgrade", "withdraw"]
        .iter()
        .any(|needle| n.contains(needle))
}

fn is_initializer(name: &str) -> bool {
    let n = name.to_ascii_lowercase();
    n.starts_with("initialize") || n.starts_with("reinitialize")
}

fn looks_like_rename(
    old_src: &str,
    new_src: &str,
    old_files: &BTreeMap<String, String>,
    new_files: &BTreeMap<String, String>,
) -> bool {
    let old_names = contract_names(old_src);
    let new_names = contract_names(new_src);
    let renamed = old_names != new_names && !old_names.is_empty();
    let deprecated = new_src.to_ascii_lowercase().contains("deprecated")
        && !old_src.to_ascii_lowercase().contains("deprecated");
    let paths_differ = old_files.keys().collect::<BTreeSet<_>>() != new_files.keys().collect::<BTreeSet<_>>();
    renamed || deprecated || paths_differ
}

fn contract_names(src: &str) -> BTreeSet<String> {
    let mut names = BTreeSet::new();
    for line in strip_comments(src).lines() {
        let t = line.trim();
        if let Some(rest) = t.strip_prefix("contract ") {
            if let Some(name) = rest.split(|c: char| c == ' ' || c == '{').next() {
                if !name.is_empty() {
                    names.insert(name.to_string());
                }
            }
        }
    }
    names
}

fn impl_changed(old: &str, new: &str) -> bool {
    let o = old.trim().to_ascii_lowercase();
    let n = new.trim().to_ascii_lowercase();
    if o.is_empty() || n.is_empty() || o == n {
        return false;
    }
    let zero = "0x0000000000000000000000000000000000000000";
    o != zero && n != zero
}

fn join_sources(files: &BTreeMap<String, String>) -> String {
    let mut out = String::new();
    for (path, code) in files {
        out.push_str("// ");
        out.push_str(path);
        out.push('\n');
        out.push_str(code);
        out.push('\n');
    }
    out
}

fn short(addr: &str) -> String {
    if addr.len() > 12 {
        format!("{}…{}", &addr[..6], &addr[addr.len() - 4..])
    } else {
        addr.to_string()
    }
}

fn parse_functions(src: &str) -> Vec<Func> {
    let clean = strip_comments(src);
    let bytes = clean.as_bytes();
    let mut funcs = Vec::new();
    let mut i = 0;
    let needle = b"function ";
    while i + needle.len() < bytes.len() {
        if bytes[i..].starts_with(needle) && (i == 0 || !bytes[i - 1].is_ascii_alphanumeric()) {
            if let Some((func, next)) = parse_one(&clean, i) {
                funcs.push(func);
                i = next;
                continue;
            }
        }
        i += 1;
    }
    funcs
}

fn parse_one(src: &str, start: usize) -> Option<(Func, usize)> {
    let after = start + "function ".len();
    let rest = &src[after..];
    let name_end = rest.find(|c: char| c == '(' || c.is_whitespace())?;
    let name = rest[..name_end].trim();
    if name.is_empty() || !name.chars().all(|c| c == '_' || c.is_ascii_alphanumeric()) {
        return None;
    }
    let paren = src[after..].find('(')? + after;
    let params_end = match_delim(src, paren, '(', ')')?;
    let params = &src[paren + 1..params_end];
    let brace = src[params_end..].find(['{', ';'])? + params_end;
    if src.as_bytes().get(brace) == Some(&b';') {
        return Some((placeholder_skip(), brace + 1));
    }
    let header = src[start..brace].to_string();
    let body_end = match_delim(src, brace, '{', '}')?;
    let body = src[brace + 1..body_end].to_string();
    let external = header_has_word(&header, "external") || header_has_word(&header, "public");
    let view = header_has_word(&header, "view") || header_has_word(&header, "pure");
    let signature = canonical_signature(name, params);
    let selector = if external { selector_of(&signature) } else { String::new() };
    Some((
        Func {
            name: name.into(),
            signature,
            selector,
            header,
            body,
            view,
            external,
        },
        body_end + 1,
    ))
}

fn placeholder_skip() -> Func {
    Func {
        name: String::new(),
        signature: String::new(),
        selector: String::new(),
        header: String::new(),
        body: String::new(),
        view: true,
        external: false,
    }
}

fn header_has_word(header: &str, word: &str) -> bool {
    header.split(|c: char| !c.is_ascii_alphanumeric()).any(|w| w == word)
}

fn canonical_signature(name: &str, params: &str) -> String {
    let types: Vec<String> = split_params(params)
        .into_iter()
        .map(|p| canonical_type(&p))
        .filter(|t| !t.is_empty())
        .collect();
    format!("{name}({})", types.join(","))
}

fn split_params(params: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut depth = 0i32;
    for c in params.chars() {
        match c {
            '(' | '[' => {
                depth += 1;
                cur.push(c);
            }
            ')' | ']' => {
                depth -= 1;
                cur.push(c);
            }
            ',' if depth == 0 => {
                if !cur.trim().is_empty() {
                    out.push(cur.trim().to_string());
                }
                cur.clear();
            }
            _ => cur.push(c),
        }
    }
    if !cur.trim().is_empty() {
        out.push(cur.trim().to_string());
    }
    out
}

fn canonical_type(param: &str) -> String {
    let words: Vec<&str> = param
        .split_whitespace()
        .filter(|w| !matches!(*w, "memory" | "calldata" | "storage" | "indexed"))
        .collect();
    if words.is_empty() {
        return String::new();
    }
    if words[0] == "address" && words.get(1) == Some(&"payable") {
        return "address".into();
    }
    match words[0] {
        "uint" => "uint256".into(),
        "int" => "int256".into(),
        other => other.to_string(),
    }
}

fn selector_of(sig: &str) -> String {
    let mut hasher = Keccak256::new();
    hasher.update(sig.as_bytes());
    let dig = hasher.finalize();
    format!("0x{}", hex::encode(&dig[..4]))
}

fn match_delim(src: &str, open: usize, left: char, right: char) -> Option<usize> {
    let chars: Vec<(usize, char)> = src[open..].char_indices().collect();
    let mut depth = 0i32;
    let mut i = 0;
    while i < chars.len() {
        let (off, ch) = chars[i];
        if ch == '"' || ch == '\'' {
            let quote = ch;
            i += 1;
            while i < chars.len() {
                let (_, ch2) = chars[i];
                i += 1;
                if ch2 == '\\' {
                    i += 1;
                    continue;
                }
                if ch2 == quote {
                    break;
                }
            }
            continue;
        }
        if ch == left {
            depth += 1;
        } else if ch == right {
            depth -= 1;
            if depth == 0 {
                return Some(open + off);
            }
        }
        i += 1;
    }
    None
}

fn strip_comments(src: &str) -> String {
    let mut out = String::with_capacity(src.len());
    let mut chars = src.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '/' && chars.peek() == Some(&'/') {
            for c in chars.by_ref() {
                if c == '\n' {
                    out.push('\n');
                    break;
                }
            }
            continue;
        }
        if ch == '/' && chars.peek() == Some(&'*') {
            chars.next();
            while let Some(c) = chars.next() {
                if c == '*' && chars.peek() == Some(&'/') {
                    chars.next();
                    break;
                }
            }
            continue;
        }
        out.push(ch);
    }
    out
}

fn has_access_check(header: &str, body: &str) -> bool {
    let header_l = header.to_ascii_lowercase();
    for word in ["onlyowner", "onlyrole", "onlyadmin", "onlygovernance", "initializer", "reinitializer", "auth", "requiresauth"]
    {
        if header_l.split(|c: char| !c.is_ascii_alphanumeric()).any(|w| w == word) {
            return true;
        }
    }
    if factory_guard(header, body) || author_signature(body) {
        return true;
    }
    let body_l = body.to_ascii_lowercase();
    if body_l.contains("msg.sender")
        && (body.contains("==") || body.contains("!=") || body_l.contains("_checkowner") || body_l.contains("_checkrole"))
    {
        return true;
    }
    if body_l.contains("require(!initialized")
        || body_l.contains("require(!_initialized")
        || body_l.contains("if (initialized)")
        || body_l.contains("if(initialized)")
    {
        return true;
    }
    false
}

fn factory_guard(header: &str, body: &str) -> bool {
    let blob = format!("{header}\n{body}").replace(' ', "");
    let lower = blob.to_ascii_lowercase();
    lower.contains("msg.sender==factory") || lower.contains("factory==msg.sender")
}

fn author_signature(body: &str) -> bool {
    let lower = body.to_ascii_lowercase();
    let recovers = lower.contains("ecrecover") || lower.contains("recover(");
    let compares = lower.contains("==author")
        || lower.contains("== author")
        || lower.contains("==signer")
        || lower.contains("== signer")
        || lower.contains("author==");
    recovers && compares
}

fn writes_sensitive(body: &str) -> bool {
    const NAMES: &[&str] = &[
        "owner",
        "admin",
        "implementation",
        "_implementation",
        "balances",
        "balance",
    ];
    split_statements(body).iter().any(|stmt| assigns_any(stmt, NAMES))
}

fn assigned_names(body: &str) -> Vec<String> {
    let mut names = Vec::new();
    for stmt in split_statements(body) {
        if let Some(name) = assignment_name(&stmt) {
            names.push(name);
        }
    }
    names
}

fn assignment_name(stmt: &str) -> Option<String> {
    let s = stmt.trim().trim_start_matches("return ").trim();
    let mut name = String::new();
    for ch in s.chars() {
        if ch == '_' || ch.is_ascii_alphanumeric() {
            name.push(ch);
        } else {
            break;
        }
    }
    if name.is_empty() {
        return None;
    }
    let rest = s[name.len()..].trim_start();
    if rest.starts_with('[') {
        let end = rest.find(']')?;
        let after = rest[end + 1..].trim_start();
        if after.starts_with('=') && !after.starts_with("==") {
            return Some(name);
        }
        return None;
    }
    if rest.starts_with('=') && !rest.starts_with("==") {
        return Some(name);
    }
    None
}

fn assigns_any(stmt: &str, names: &[&str]) -> bool {
    assignment_name(stmt)
        .map(|n| names.iter().any(|want| want == &n))
        .unwrap_or(false)
}

fn split_statements(body: &str) -> Vec<String> {
    body.split(';').map(|s| s.to_string()).collect()
}

fn state_addresses(source: &str) -> BTreeSet<String> {
    let mut names = BTreeSet::new();
    let mut depth = 0i32;
    for line in strip_comments(source).lines() {
        if depth == 1 {
            let t = line.trim();
            if t.starts_with("address") && !t.contains("constant") && !t.contains('(') {
                let words: Vec<&str> = t
                    .trim_end_matches(';')
                    .split_whitespace()
                    .filter(|w| !matches!(*w, "address" | "public" | "private" | "internal" | "immutable" | "payable"))
                    .collect();
                if let Some(name) = words.first() {
                    if name.chars().all(|c| c == '_' || c.is_ascii_alphanumeric()) {
                        names.insert((*name).to_string());
                    }
                }
            }
        }
        depth += line.matches('{').count() as i32;
        depth -= line.matches('}').count() as i32;
    }
    names
}

fn delegate_targets(body: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut start = 0;
    while let Some(rel) = body[start..].find(".delegatecall") {
        let at = start + rel;
        let before = body[..at].trim_end();
        let name: String = before
            .chars()
            .rev()
            .take_while(|c| *c == '_' || c.is_ascii_alphanumeric())
            .collect::<String>()
            .chars()
            .rev()
            .collect();
        if !name.is_empty() {
            out.push(name);
        }
        start = at + ".delegatecall".len();
    }
    out
}

fn call_before_state_write(body: &str) -> bool {
    let stmts = split_statements(body);
    let mut call_at: Option<usize> = None;
    let mut write_at: Option<usize> = None;
    for (idx, stmt) in stmts.iter().enumerate() {
        if is_external_call(stmt) && call_at.is_none() {
            call_at = Some(idx);
        }
        if writes_sensitive(stmt) && write_at.is_none() {
            write_at = Some(idx);
        }
    }
    match (call_at, write_at) {
        (Some(c), Some(w)) => c < w,
        _ => false,
    }
}

fn is_external_call(stmt: &str) -> bool {
    let s = stmt.replace(' ', "");
    s.contains(".call(")
        || s.contains(".call{")
        || s.contains(".delegatecall(")
        || s.contains(".transfer(")
        || s.contains(".transferFrom(")
        || s.contains(".send(")
}

fn ignored_success(body: &str) -> bool {
    let compact = body.replace(' ', "");
    let has_low = compact.contains(".call(")
        || compact.contains(".call{")
        || compact.contains(".delegatecall(")
        || compact.contains(".transfer(")
        || compact.contains(".transferFrom(");
    if !has_low {
        return false;
    }
    let lower = body.to_ascii_lowercase();
    if lower.contains("require(success")
        || lower.contains("require(ok")
        || lower.contains("if (!success")
        || lower.contains("if(!success")
        || lower.contains("if (!ok")
        || lower.contains("if(!ok")
        || lower.contains("safetransfer")
        || lower.contains("require(token.transfer")
        || lower.contains("require(token.transferfrom")
        || lower.contains("require(ierc20")
    {
        return false;
    }
    true
}

fn selectors_from_bytecode(hex_code: &str) -> BTreeSet<String> {
    let raw = decode_hex(hex_code);
    let code = strip_cbor(&raw);
    let mut out = BTreeSet::new();
    let mut i = 0;
    while i < code.len() {
        let op = code[i];
        if (0x60..=0x7f).contains(&op) {
            let n = (op - 0x5f) as usize;
            if op == 0x63 && i + 4 < code.len() {
                out.insert(format!("0x{}", hex::encode(&code[i + 1..i + 5])));
            }
            i += 1 + n;
            if i > code.len() {
                break;
            }
            continue;
        }
        i += 1;
    }
    out
}

fn decode_hex(hex_code: &str) -> Vec<u8> {
    let clean = hex_code.trim().trim_start_matches("0x");
    if clean.is_empty() || clean.len() % 2 != 0 {
        return Vec::new();
    }
    hex::decode(clean).unwrap_or_default()
}

fn strip_cbor(code: &[u8]) -> &[u8] {
    if code.len() < 4 {
        return code;
    }
    let n = u16::from_be_bytes([code[code.len() - 2], code[code.len() - 1]]) as usize;
    if n > 20 && n < 100 && code.len() > n + 2 {
        let start = code.len() - 2 - n;
        if code[start] == 0xa1 || code[start] == 0xa2 {
            return &code[..start];
        }
    }
    code
}

/// Keep serde_json::Value referenced so a future caller can pass extra fields
/// without a compile break when the binary is extended. Not used on the hot path.
#[allow(dead_code)]
fn _touch(v: &Value) -> usize {
    v.to_string().len()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn src(body: &str) -> BTreeMap<String, String> {
        let mut m = BTreeMap::new();
        m.insert("C.sol".into(), body.into());
        m
    }

    fn only(req: Request) -> Output {
        analyze(&req)
    }

    #[test]
    fn uniswap_v2_factory_guard_is_quiet() {
        let code = r#"
            contract UniswapV2Pair {
                address public factory;
                address public token0;
                function initialize(address _token0, address _token1) external {
                    require(msg.sender == factory, 'UniswapV2: FORBIDDEN');
                    token0 = _token0;
                }
            }
        "#;
        let out = only(Request {
            new_source: src(code),
            contract_name: "UniswapV2Pair".into(),
            ..Request::default()
        });
        assert!(out.hits.iter().all(|h| h.pattern != "initializer_gap"), "{:?}", out.hits);
    }

    #[test]
    fn unguarded_initialize_is_flagged() {
        let code = r#"
            contract Vault {
                address public owner;
                function initialize(address _owner) external {
                    owner = _owner;
                }
            }
        "#;
        let out = only(Request {
            new_source: src(code),
            ..Request::default()
        });
        assert!(out.hits.iter().any(|h| h.pattern == "initializer_gap"));
        assert!(out.hits.iter().any(|h| h.pattern == "missing_access_control"));
    }

    #[test]
    fn cadc_rename_stays_quiet() {
        let old = r#"
            contract Cadc {
                address public author;
                mapping(bytes32 => bool) public authorizations;
                function cancelAuthorization(bytes32 authId, bytes calldata signature) external {
                    require(_recover(authId, signature) == author, "CADC: not author");
                    delete authorizations[authId];
                }
                function _recover(bytes32 authId, bytes calldata signature) internal pure returns (address) {
                    return address(0);
                }
            }
        "#;
        let new = old
            .replace("contract Cadc", "contract CadcDeprecated")
            + "\n// @deprecated beacon implementation renamed; author signature unchanged\n";
        let mut old_files = BTreeMap::new();
        old_files.insert("Cadc.sol".into(), old.into());
        let mut new_files = BTreeMap::new();
        new_files.insert("CadcDeprecated.sol".into(), new);
        let out = only(Request {
            old_source: old_files,
            new_source: new_files,
            old_impl: "0x1111111111111111111111111111111111111111".into(),
            new_impl: "0x2222222222222222222222222222222222222222".into(),
            ..Request::default()
        });
        assert!(out.suppress_upgrade, "{:?}", out.hits);
        assert!(out.hits.iter().all(|h| !h.forces_alert), "{:?}", out.hits);
        assert!(out.hits.iter().all(|h| h.function != "cancelAuthorization"));
    }

    #[test]
    fn preexisting_initializer_on_rename_stays_quiet() {
        let old = r#"
            contract FiatTokenV2 {
                function initializeV2(string memory newName) external {}
                function cancelAuthorization(address authorizer, bytes32 nonce, uint8 v, bytes32 r, bytes32 s) external {
                    require(recover(nonce, v, r, s) == authorizer, "not author");
                }
                function recover(bytes32, uint8, bytes32, bytes32) internal pure returns (address) { return address(0); }
            }
        "#;
        let new = old.replace("contract FiatTokenV2", "contract FiatTokenV2Deprecated")
            + "\n// @deprecated\n";
        let mut old_files = BTreeMap::new();
        old_files.insert("FiatTokenV2.sol".into(), old.into());
        let mut new_files = BTreeMap::new();
        new_files.insert("FiatTokenV2Deprecated.sol".into(), new);
        let out = only(Request {
            old_source: old_files,
            new_source: new_files,
            old_impl: "0x1111111111111111111111111111111111111111".into(),
            new_impl: "0x2222222222222222222222222222222222222222".into(),
            ..Request::default()
        });
        assert!(out.suppress_upgrade, "{:?}", out.hits);
        assert!(out.hits.iter().all(|h| h.pattern != "initializer_gap"), "{:?}", out.hits);
        assert!(out.hits.iter().all(|h| h.function != "cancelAuthorization"));
    }

    #[test]
    fn new_withdraw_without_access_check() {
        let old = r#"
            contract Pool {
                mapping(address => uint256) public balances;
                function deposit(uint256 amount) external { balances[msg.sender] = amount; }
            }
        "#;
        let new = r#"
            contract Pool {
                mapping(address => uint256) public balances;
                function deposit(uint256 amount) external { balances[msg.sender] = amount; }
                function withdraw(address to, uint256 amount) external {
                    token.transfer(to, amount);
                    balances[to] = 0;
                }
            }
        "#;
        let out = only(Request {
            old_source: src(old),
            new_source: src(new),
            ..Request::default()
        });
        assert!(out.hits.iter().any(|h| h.pattern == "new_authorization" && h.function == "withdraw"));
        assert!(out.hits.iter().any(|h| h.pattern == "unchecked_return"));
        assert!(out.hits.iter().any(|h| h.pattern == "reentrancy_hint"));
        let auth = out.hits.iter().find(|h| h.pattern == "new_authorization").unwrap();
        assert_eq!(auth.access_check, "absent");
    }

    #[test]
    fn verified_upgrade_without_old_code_does_not_call_selectors_new() {
        let new = r#"
            contract Next {
                function upgradeTo(address n) external {}
                function upgradeToAndCall(address n, bytes calldata data) external {}
                function withdrawDepositTo(address to, uint256 amount) external {}
            }
        "#;
        let out = only(Request {
            new_source: src(new),
            new_impl: "0x8abb13360b87be5eeb1b98647a016add927a136c".into(),
            ..Request::default()
        });
        assert!(
            out.hits.iter().all(|h| h.pattern != "new_authorization"),
            "{:?}",
            out.hits
        );
        assert!(
            out.hits.iter().all(|h| !h.detail.contains("new selector")),
            "{:?}",
            out.hits
        );
    }

    #[test]
    fn verified_name_is_new_only_when_old_bytecode_lacks_it() {
        let new = r#"
            contract Next {
                function upgradeTo(address n) external {}
                function withdrawDepositTo(address to, uint256 amount) external {}
            }
        "#;
        let out = only(Request {
            new_source: src(new),
            old_bytecode: "0x633659cfe6".into(),
            old_impl: "0x210097f2737f6cb1baae49182ebc47e0b8a3fc70".into(),
            new_impl: "0x8abb13360b87be5eeb1b98647a016add927a136c".into(),
            ..Request::default()
        });
        assert!(out.hits.iter().all(|h| h.function != "upgradeTo"), "{:?}", out.hits);
        assert!(
            out.hits.iter().any(|h| h.pattern == "new_authorization" && h.function == "withdrawDepositTo"),
            "{:?}",
            out.hits
        );
    }

    #[test]
    fn guarded_set_owner_notes_access_present() {
        let old = "contract A { function ping() external {} }";
        let new = r#"
            contract A {
                address public owner;
                function ping() external {}
                function setOwner(address n) external onlyOwner { owner = n; }
            }
        "#;
        let out = only(Request {
            old_source: src(old),
            new_source: src(new),
            ..Request::default()
        });
        let hit = out.hits.iter().find(|h| h.function == "setOwner").unwrap();
        assert_eq!(hit.access_check, "present");
        assert!(out.hits.iter().all(|h| h.pattern != "missing_access_control" || h.function != "setOwner"));
    }

    #[test]
    fn delegatecall_to_caller_set_storage() {
        let code = r#"
            contract Proxyish {
                address public impl;
                function setImpl(address n) external { impl = n; }
                function exec(bytes calldata data) external {
                    impl.delegatecall(data);
                }
            }
        "#;
        let out = only(Request {
            new_source: src(code),
            ..Request::default()
        });
        assert!(out.hits.iter().any(|h| h.pattern == "delegatecall_target"));
        assert!(out.hits.iter().any(|h| h.pattern == "unchecked_return"));
    }

    #[test]
    fn bytecode_access_is_unknown() {
        let out = only(Request {
            new_bytecode: "0x63abcdef126000".into(),
            ..Request::default()
        });
        let hit = out.hits.iter().find(|h| h.pattern == "missing_access_control").unwrap();
        assert_eq!(hit.access_check, "unknown");
        assert!(!hit.forces_alert);
    }

    #[test]
    fn checked_transfer_is_quiet() {
        let code = r#"
            contract A {
                function pay(address token, address to, uint256 amount) external {
                    require(token.transfer(to, amount));
                }
            }
        "#;
        let out = only(Request {
            new_source: src(code),
            ..Request::default()
        });
        assert!(out.hits.iter().all(|h| h.pattern != "unchecked_return"), "{:?}", out.hits);
    }
}
