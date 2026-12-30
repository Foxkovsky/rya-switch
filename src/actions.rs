//! Explicit actions only. This module never monitors the keyboard or reads a selection.
mod preview;
mod search;
mod share;
mod updates;

pub use preview::{expansion, preview, warm_up};
pub use search::{search, search_text, suggestions};
pub use share::{draft, valid_link};
pub use updates::updates;
