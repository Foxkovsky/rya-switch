//! Dated diary records. The tab separator cannot occur in legacy lines,
//! user text, or an application name accepted by this module.
use super::*;
use std::fmt::Write as _;
use std::time::{SystemTime, UNIX_EPOCH};

pub(super) fn now() -> Result<u64> {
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

pub(super) fn next_expiry(data: &Secret, cfg: &Config) -> Result<Option<u64>> {
    let days = cfg.get("diary-days").parse::<u64>().map_err(|_| BAD)?;
    let mut first = None;
    for line in std::str::from_utf8(&data.0).map_err(|_| BAD)?.lines() {
        if let Some(t) = decode(line)?.time {
            first = Some(first.map_or(t, |a: u64| a.min(t)));
        }
    }
    Ok(first.map(|t| t + days * 86400))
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
    if s.len() != 10
        || !s.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 4 | 7) {
                b == b'-'
            } else {
                b.is_ascii_digit()
            }
        })
    {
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

// Each match points into a single decrypted snapshot. Never identify records
// by text alone: an adjacent day can contain exactly the same line.
pub(super) struct Matches {
    rows: Vec<(usize, std::ops::Range<usize>)>,
    pub(super) period: Option<(String, String)>,
}

fn period<'a>(dates: &[&'a str]) -> Result<Option<(&'a str, &'a str)>> {
    match dates {
        [] => Ok(None),
        [a] if is_date(a) => Ok(Some((*a, *a))),
        [a, b] if is_date(a) && is_date(b) && a <= b => Ok(Some((*a, *b))),
        _ => Err("Укажите одну дату или период в формате ГГГГ-ММ-ДД, по UTC.".into()),
    }
}

impl Matches {
    pub(super) fn select(data: &Secret, args: &[&str], query: Option<&str>) -> Result<Self> {
        let dates = args
            .iter()
            .copied()
            .filter(|s| !s.starts_with("--"))
            .collect::<Vec<_>>();
        let range = period(&dates)?;
        if args.iter().any(|a| {
            a.starts_with("--")
                && *a != "--oldest"
                && !(query.is_some() && matches!(*a, "--case" | "--word"))
        }) {
            return Err("Неизвестный параметр дневника.".into());
        }
        let case = args.contains(&"--case");
        let whole = args.contains(&"--word");
        let needle = query
            .filter(|q| !q.is_empty())
            .map(|q| if case { q.to_owned() } else { q.to_lowercase() });
        let source = std::str::from_utf8(&data.0).map_err(|_| BAD)?;
        let mut rows = Vec::new();
        let mut end = source.len();
        for (i, line) in source.split_terminator('\n').rev().enumerate() {
            let start = end - line.len() - 1;
            let span = start..end;
            end = start;
            let row = decode(line)?;
            if let Some((from, to)) = range {
                let Some(time) = row.time else { continue };
                let stamp = date(time)?;
                if &stamp[..10] < from || &stamp[..10] > to {
                    continue;
                }
            }
            if let Some(q) = &needle {
                let folded;
                let text = if case {
                    row.text
                } else {
                    folded = row.text.to_lowercase();
                    &folded
                };
                if !matches_word(text, q, whole) {
                    continue;
                }
            }
            rows.push((i + 1, span));
        }
        if args.contains(&"--oldest") {
            rows.reverse();
        }
        Ok(Self {
            rows,
            period: range.map(|(a, b)| (a.to_owned(), b.to_owned())),
        })
    }

    pub(super) fn count(&self) -> usize {
        self.rows.len()
    }

    pub(super) fn item<'a>(&self, data: &'a Secret, index: usize) -> Result<(String, &'a str)> {
        let (n, span) = self.rows.get(index).ok_or("Такой записи нет.")?;
        let line = std::str::from_utf8(&data.0[span.start..span.end - 1]).map_err(|_| BAD)?;
        let row = decode(line)?;
        let stamp = row
            .time
            .map(date)
            .transpose()?
            .unwrap_or_else(|| "без даты".into());
        Ok((
            format!("{n}  {stamp}  {}  {}", row.app, row.group),
            row.text,
        ))
    }

    pub(super) fn render(&self, data: &Secret, rtf: bool) -> Result<String> {
        let mut output = String::new();
        if rtf {
            output.push_str("{\\rtf1\\ansi\\uc1\n");
        }
        for i in 0..self.count() {
            let (meta, text) = self.item(data, i)?;
            if rtf {
                rtf_line(&mut output, &format!("{meta}  {text}"));
            } else {
                writeln!(output, "{meta}  {text}").unwrap();
            }
        }
        if rtf {
            output.push('}');
        } else {
            output.pop();
        }
        Ok(output)
    }

    pub(super) fn export(&self, data: &Secret, path: &Path) -> Result<String> {
        let output = Secret(self.render(data, true)?.into_bytes());
        write(path, &output.0, false)?;
        Ok("Открытый текст записан в новый файл RTF.".into())
    }

    pub(super) fn without_matches(&self, data: &Secret) -> Result<Secret> {
        if self.period.is_none() {
            return Err("Для удаления выберите дату или период.".into());
        }
        let mut kept = Secret(Vec::with_capacity(data.0.len()));
        let mut offset = 0;
        // Walk from the beginning of the file, regardless of display order.
        let reverse = self.rows.len() >= 2 && self.rows[0].0 < self.rows[1].0;
        for i in 0..self.count() {
            let span = &self.rows[if reverse { self.count() - i - 1 } else { i }].1;
            kept.0.extend_from_slice(&data.0[offset..span.start]);
            offset = span.end;
        }
        kept.0.extend_from_slice(&data.0[offset..]);
        Ok(kept)
    }
}

pub(super) fn show(
    data: &Secret,
    action: &str,
    rest: &[&str],
    query: Option<&Secret>,
) -> Result<String> {
    if let ("get", [n]) = (action, rest) {
        let index = n
            .parse::<usize>()
            .ok()
            .and_then(|i| i.checked_sub(1))
            .ok_or("Укажите номер записи от 1.")?;
        let source = std::str::from_utf8(&data.0).map_err(|_| BAD)?;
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
    let query = query
        .map(|s| {
            std::str::from_utf8(&s.0)
                .map(|s| s.trim_end_matches('\n'))
                .map_err(|_| BAD)
        })
        .transpose()?;
    let found = Matches::select(data, args, query)?;
    if let Some(path) = file {
        found.export(data, path)
    } else {
        found.render(data, false)
    }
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
