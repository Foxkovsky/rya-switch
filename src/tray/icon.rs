//! Keep the application's R/Я artwork. The illuminated letter and the direction
//! of the arrow indicate the current layout. The other corner shows the mode.
use super::State;

pub(super) const SIZES: [usize; 6] = [16, 22, 24, 32, 48, 64];
type Rgb = [u8; 3];
const MINT: Rgb = [112, 232, 203];
const AMBER: Rgb = [255, 202, 128];
const WHITE: Rgb = [249, 251, 255];

// All geometry uses a 16-unit square. No panel fonts or system themes needed.
fn rounded(x: f32, y: f32, w: f32, h: f32, radius: f32) -> bool {
    let dx = (x.abs() - w + radius).max(0.);
    let dy = (y.abs() - h + radius).max(0.);
    dx * dx + dy * dy <= radius * radius
}

fn flag(state: State, x: f32, y: f32, size: usize) -> Rgb {
    // x and y run from 0 to 1 within the flag.
    if state.layout == "RU" {
        return [WHITE, [28, 91, 190], [228, 52, 62]][((y * 3.) as usize).min(2)];
    }
    let red = [219, 40, 61];
    let blue = [29, 57, 134];
    if state.british {
        let (u, v) = (x - 0.5, y - 0.5);
        let axis = (u.abs() * 1.6).min(v.abs());
        let diagonal = u.abs() - v.abs();
        if axis < 0.10 || axis > 0.17 && (diagonal + 0.03 * (u * v).signum()).abs() < 0.048 {
            red
        } else if axis < 0.17 || diagonal.abs() < 0.13 {
            WHITE
        } else {
            blue
        }
    } else if x < 0.44 && y < 0.54 {
        let rows = match size {
            0..=24 => 3,
            25..=32 => 5,
            _ => 9,
        };
        let v = y * rows as f32 / 0.54;
        let cols = if rows == 9 { 6 } else { rows } - (v as usize % 2);
        let u = x * cols as f32 / 0.44;
        if (u.fract() - 0.5).abs() < 0.22 && (v.fract() - 0.5).abs() < 0.30 {
            WHITE
        } else {
            blue
        }
    } else if ((y * if size < 24 { 7. } else { 13. }) as usize).is_multiple_of(2) {
        red
    } else {
        WHITE
    }
}

// The SVG shaft and both arms terminate at the very same tip. Work in
// 16-unit coordinates, with round caps, for the flag and unknown variants.
fn running(x: f32, y: f32, paused: bool) -> bool {
    if paused {
        return rounded(x.abs() - 1.2, y, 0.72, 1.72, 0.34);
    }
    let tip = 2.125;
    let d = ((tip - x + y.abs()) * 0.5).clamp(0., 1.15);
    rounded(x, y, tip + 0.54, 0.54, 0.54)
        || (x - tip + d).powi(2) + (y.abs() - d).powi(2) <= 0.54 * 0.54
}

fn mode(x: f32, y: f32, automatic: bool) -> bool {
    if automatic {
        let u = (x.abs() / 2.55).min(1.);
        y.abs() < 2.03 * (1. - u) * (1. - 0.60 * u)
    } else {
        rounded(x, y, 2.1, 0.64, 0.60)
    }
}

fn sample(state: State, x: f32, y: f32, size: usize) -> Rgb {
    let known = matches!(state.layout, "RU" | "EN");
    let show_flag = state.flags && known;
    if known && !show_flag {
        // Only the two indicator corners reach this function. The active
        // arrow is preserved from the logo; pause replaces it in place.
        let left = x < 8.;
        let (cx, cy) = if left { (4.875, 12.22) } else { (11.125, 3.78) };
        let active = left == (state.layout == "EN");
        if active && state.paused && running(x - cx, y - cy, true) {
            return if left { MINT } else { AMBER };
        }
        if !active && !state.auto && mode(x - cx, y - cy, false) {
            return if left { MINT } else { AMBER };
        }
        return background(x, y);
    }
    let run_y = if show_flag { 12.65 } else { 3.78 };
    if running(x - 11.125, y - run_y, state.paused) {
        return AMBER;
    }
    if mode(x - 4.875, y - 12.65, state.auto) {
        return MINT;
    }
    if show_flag {
        if rounded(x - 8., y - 5.8, 6.65, 4.2, 0.78) {
            return flag(state, (x - 1.35) / 13.3, (y - 1.6) / 8.4, size);
        }
    } else if !known && rounded(x - 8., y - 8., 4.25, 1.05, 0.8) {
        return WHITE;
    }
    background(x, y)
}

fn background(x: f32, y: f32) -> Rgb {
    // Same linear gradient as the bundled layout-switcher.svg.
    let t = ((0.4 * x + y) / (16. * 1.16)).min(1.);
    [25. - t * 13., 66. - t * 45., 81. - t * 46.].map(|v| v.round() as u8)
}

impl State {
    /// Straight RGBA, matching GdkPixbuf. Use the actual hicolor PNG at each
    /// size. Keep its silhouette and the active glyph, including antialiasing.
    pub(super) fn pixels(self, size: usize) -> Vec<u8> {
        let mut pixels = crate::brand::rgba(size);
        let letters = !self.flags && matches!(self.layout, "RU" | "EN");
        const GRID: usize = 4;
        let step = 16. / (size * GRID) as f32;
        for (index, px) in pixels.as_chunks_mut::<4>().0.iter_mut().enumerate() {
            if px[3] == 0 {
                continue;
            }
            let x = ((index % size) as f32 + 0.5) * 16. / size as f32;
            let y = ((index / size) as f32 + 0.5) * 16. / size as f32;
            let left = x < 8.;
            let active = left == (self.layout == "EN");
            // Copy the active half directly, preserving the approved artwork
            // even where a 16px glyph and the arrow share antialiased edges.
            let indicator = if left { y >= 10.31 } else { y <= 5.69 };
            let replace_arrow = if active { self.paused } else { !self.auto };
            if letters && !(indicator && replace_arrow) {
                if !active {
                    for (ch, bg) in px[..3].iter_mut().zip(background(x, y)) {
                        *ch = ((bg as u16 * 6 + *ch as u16 * 4) / 10) as u8;
                    }
                }
                continue;
            }
            let mut sum = [0u32; 3];
            for dy in 0..GRID {
                for dx in 0..GRID {
                    let x = ((index % size * GRID + dx) as f32 + 0.5) * step;
                    let y = ((index / size * GRID + dy) as f32 + 0.5) * step;
                    let rgb = sample(self, x, y, size);
                    for i in 0..3 {
                        sum[i] += rgb[i] as u32;
                    }
                }
            }
            for i in 0..3 {
                px[i] = ((sum[i] + 8) / 16) as u8;
            }
        }
        pixels
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn states() -> impl Iterator<Item = (&'static str, State)> {
        [
            ("ru", "RU"),
            ("en", "EN"),
            ("rf", "RU"),
            ("us", "EN"),
            ("gb", "EN"),
            ("unknown", "—"),
        ]
        .into_iter()
        .flat_map(|(name, layout)| {
            (0..4).map(move |bits| {
                (
                    name,
                    State {
                        layout,
                        flags: matches!(name, "rf" | "us" | "gb"),
                        british: name == "gb",
                        paused: bits & 1 != 0,
                        auto: bits & 2 != 0,
                        ..State::default()
                    },
                )
            })
        })
    }

    #[test]
    fn active_letter_and_arrow_match_the_logo_pixel_for_pixel() {
        for size in SIZES {
            let logo = crate::brand::rgba(size);
            for layout in ["EN", "RU"] {
                let state = State {
                    layout,
                    auto: true,
                    ..State::default()
                };
                let active = state.pixels(size);
                let mut dimmed = 0;
                let pixels = logo
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .zip(active.as_chunks::<4>().0);
                for (i, (source, rendered)) in pixels.enumerate() {
                    assert_eq!(rendered[3], source[3]);
                    if (i % size < size / 2) == (layout == "EN") {
                        assert_eq!(rendered, source, "{layout} at {size}px");
                    } else if source[3] != 0 && source[1] > 170 {
                        assert!(rendered[1] < source[1]);
                        dimmed += 1;
                    }
                }
                assert!(dimmed > 0);
            }
        }
    }

    #[test]
    fn distinct_in_monochrome_at_every_size() {
        for size in SIZES {
            let mut seen = std::collections::HashSet::new();
            for (name, state) in states() {
                let rgba = state.pixels(size);
                assert_eq!(rgba.len(), size * size * 4);
                assert_eq!(rgba[3], 0);
                let mask: Vec<bool> = rgba
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .map(|p| 3 * p[0] as u16 + 6 * p[1] as u16 + p[2] as u16 >= 1200)
                    .collect();
                assert!(seen.insert(mask), "{name} at {size}px");
            }
        }
    }

    #[test]
    #[ignore = "opt-in export of raw RGBA samples to a new directory"]
    fn export_status() {
        let out = std::path::PathBuf::from(std::env::var_os("LAYOUT_TRAY_EXPORT").unwrap());
        assert!(out.is_absolute());
        std::fs::create_dir(&out).unwrap();
        for (name, state) in states() {
            let mode = if state.auto { "auto" } else { "manual" };
            let live = if state.paused { "paused" } else { "running" };
            for size in SIZES {
                let uuid = std::fs::read_to_string("/proc/sys/kernel/random/uuid").unwrap();
                let file = format!("tray-{name}-{mode}-{live}-{size}-{}.rgba", uuid.trim());
                std::fs::write(out.join(file), state.pixels(size)).unwrap();
            }
        }
    }
}
