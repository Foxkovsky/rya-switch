//! Dated diary records. The tab separator cannot occur in legacy lines,
//! user text, or an application name accepted by this module.
use super::*;
use std::fmt::Write as _;
use std::time::{SystemTime, UNIX_EPOCH};

fn now() -> Result<u64> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .map_err(|_| "Проверьте системное время.".into())
}

#[derive(Debug)]
struct Row<'a> {
    time: Option<u64>,
    app: &'a str,
    group: &'a str,
    text: &'a str,
}

fn name(app: &str) -> bool {
    !app.is_empty()
        && app.len() <= 64
        && app
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn decode(s: &str) -> Result<Row<'_>> {
    if valid_line(s) {
        return Ok(Row {
            time: None,
            app: "legacy",
            group: "-",
            text: s,
        });
    }
    let mut fields = s.splitn(4, '\t');
    let time = fields
        .next()
        .and_then(|v| v.parse::<u64>().ok())
        .filter(|v| *v <= 253402300799)
        .ok_or(BAD)?;
    let app = fields.next().filter(|a| name(a)).ok_or(BAD)?;
    let group = fields
        .next()
        .filter(|v| v.len() == 16 && v.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or(BAD)?;
    let text = fields.next().filter(|v| valid_line(v)).ok_or(BAD)?;
    Ok(Row {
        time: Some(time),
        app,
        group,
        text,
    })
}

pub(super) fn valid(s: &str) -> bool {
    decode(s).is_ok()
}

pub(super) fn dated(text: &str, app: &str, group: u64) -> Result<Secret> {
    if !valid_line(text) {
        return Err("Выделите одну строку без управляющих символов.".into());
    }
    let app = if name(app) { app } else { "editor" };
    let mut row = Secret(Vec::with_capacity(text.len() + 128));
    writeln!(&mut row.0, "{}\t{app}\t{group:016x}\t{text}", now()?).map_err(|_| IO)?;
    Ok(row)
}

fn without_expired(data: &Secret, cutoff: u64) -> Result<Option<Secret>> {
    let source = std::str::from_utf8(&data.0).map_err(|_| BAD)?;
    let mut out = Secret(Vec::with_capacity(data.0.len()));
    for line in source.split_terminator('\n') {
        if decode(line)?.time.is_none_or(|t| t > cutoff) {
            out.0.extend_from_slice(line.as_bytes());
            out.0.push(b'\n');
        }
    }
    Ok((out.0.len() != data.0.len()).then_some(out))
}

pub(super) fn expire(data: &Secret, cfg: &Config) -> Result<Option<Secret>> {
    let days = cfg.get("diary-days").parse::<u64>().map_err(|_| BAD)?;
    without_expired(data, now()?.saturating_sub(days * 86400))
}

fn date(ts: u64) -> Result<String> {
    let time = libc::time_t::try_from(ts).map_err(|_| BAD)?;
    let mut parts = std::mem::MaybeUninit::uninit();
    // SAFETY: gmtime_r writes a complete tm into the caller's storage on success.
    let tm = unsafe {
        if libc::gmtime_r(&time, parts.as_mut_ptr()).is_null() {
            return Err(BAD.into());
        }
        parts.assume_init()
    };
    Ok(format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
        tm.tm_year + 1900,
        tm.tm_mon + 1,
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min,
        tm.tm_sec
    ))
}

fn is_date(s: &str) -> bool {
    if s.len() != 10 || !s.is_ascii() || &s[4..5] != "-" || &s[7..8] != "-" {
        return false;
    }
    let (Ok(y), Ok(m), Ok(d)) = (
        s[..4].parse::<u16>(),
        s[5..7].parse::<u8>(),
        s[8..].parse::<u8>(),
    ) else {
        return false;
    };
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    (1970..=9999).contains(&y)
        && (1..=12).contains(&m)
        && d != 0
        && d <= [
            0,
            31,
            28 + u8::from(leap),
            31,
            30,
            31,
            30,
            31,
            31,
            30,
            31,
            30,
            31,
        ][m as usize]
}

fn matches_word(text: &str, query: &str, whole: bool) -> bool {
    let word = |c: char| c.is_alphanumeric() || c == '_';
    text.match_indices(query).any(|(i, _)| {
        !whole
            || (!text[..i].chars().next_back().is_some_and(word)
                && !text[i + query.len()..].chars().next().is_some_and(word))
    })
}

fn rtf_line(out: &mut String, line: &str) {
    for ch in line.encode_utf16() {
        match ch {
            92 | 123 | 125 => {
                out.push('\\');
                out.push(ch as u8 as char);
            }
            32..=126 => out.push(ch as u8 as char),
            _ => write!(out, "\\u{}?", ch as i16).unwrap(),
        }
    }
    out.push_str("\\par\n");
}

pub(super) fn show(
    data: &Secret,
    action: &str,
    rest: &[&str],
    query: Option<&Secret>,
) -> Result<String> {
    let source = std::str::from_utf8(&data.0).map_err(|_| BAD)?;
    if let ("get", [n]) = (action, rest) {
        let index = n
            .parse::<usize>()
            .ok()
            .and_then(|i| i.checked_sub(1))
            .ok_or("Укажите номер записи от 1.")?;
        let line = source
            .split_terminator('\n')
            .rev()
            .nth(index)
            .ok_or("Такой записи нет.")?;
        return Ok(decode(line)?.text.to_owned());
    }
    let (file, args) = if action == "rtf" {
        let (file, args) = rest
            .split_first()
            .ok_or("Укажите путь к новому файлу RTF.")?;
        (Some(Path::new(file)), args)
    } else {
        (None, rest)
    };
    let dates = args
        .iter()
        .copied()
        .filter(|s| !s.starts_with("--"))
        .collect::<Vec<_>>();
    let period = match dates.as_slice() {
        [] => None,
        [a] if is_date(a) => Some((*a, *a)),
        [a, b] if is_date(a) && is_date(b) && a <= b => Some((*a, *b)),
        _ => return Err("Укажите одну дату или период в формате ГГГГ-ММ-ДД, по UTC.".into()),
    };
    if args.iter().any(|a| {
        a.starts_with("--")
            && *a != "--oldest"
            && !(action == "find" && matches!(*a, "--case" | "--word"))
    }) {
        return Err("Неизвестный параметр дневника.".into());
    }
    let normalize = |s: &str| {
        if args.contains(&"--case") {
            s.to_owned()
        } else {
            s.to_lowercase()
        }
    };
    let needle = query
        .map(|q| {
            std::str::from_utf8(&q.0)
                .map(|s| normalize(s.trim_end_matches('\n')))
                .map_err(|_| BAD)
        })
        .transpose()?;
    let mut rows = source
        .split_terminator('\n')
        .rev()
        .enumerate()
        .collect::<Vec<_>>();
    if args.contains(&"--oldest") {
        rows.reverse();
    }
    let mut output = String::new();
    if file.is_some() {
        output.push_str("{\\rtf1\\ansi\\uc1\n");
    }
    for (i, line) in rows {
        let row = decode(line)?;
        let stamp = row
            .time
            .map(date)
            .transpose()?
            .unwrap_or_else(|| "без даты".into());
        if let Some((from, to)) = period
            && (row.time.is_none() || &stamp[..10] < from || &stamp[..10] > to)
        {
            continue;
        }
        if let Some(q) = &needle
            && !matches_word(&normalize(row.text), q, args.contains(&"--word"))
        {
            continue;
        }
        let entry = format!(
            "{}  {}  {}  {}  {}",
            i + 1,
            stamp,
            row.app,
            row.group,
            row.text
        );
        if file.is_some() {
            rtf_line(&mut output, &entry);
        } else {
            writeln!(output, "{entry}").unwrap();
        }
    }
    if let Some(path) = file {
        output.push('}');
        write(path, &Secret(output.into_bytes()).0, false)?;
        return Ok("Открытый текст записан в новый файл RTF.".into());
    }
    output.pop();
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn legacy_expiry_and_period_filter() {
        let data=Secret("старая строка\n86400\txed\t0000000000000001\tМир\n172800\txed\t0000000000000002\tмирный мир\n".as_bytes().to_vec());
        let search = Secret("мир\n".as_bytes().to_vec());
        let found = show(&data, "find", &["1970-01-02", "--word"], Some(&search)).unwrap();
        assert!(found.contains("Мир") && !found.contains("мирный"));
        assert!(
            show(&data, "find", &["1970-01-02", "--case"], Some(&search))
                .unwrap()
                .is_empty()
        );
        assert!(show(&data, "list", &["2026-02-29"], None).is_err());
        assert!(is_date("2024-02-29"));
        let kept = without_expired(&data, 86400).unwrap().unwrap();
        assert_eq!(show(&kept, "get", &["2"], None).unwrap(), "старая строка");
        assert!(without_expired(&kept, 172799).unwrap().is_none());
        assert!(!valid("0\tbad\t0\ttext"));
    }
    #[test]
    fn unicode_rtf_escapes_control_words_and_surrogates() {
        let mut rtf = String::new();
        rtf_line(&mut rtf, "я{\\}🙂");
        assert_eq!(rtf, "\\u1103?\\{\\\\\\}\\u-10179?\\u-8638?\\par\n");
    }
}
