use nav_core::Render;

pub struct Basic;

impl Render for Basic {
    fn render(&self) -> &'static str {
        "basic"
    }
}

#[cfg(feature = "alternate")]
pub struct Alternate;

#[cfg(feature = "alternate")]
impl Render for Alternate {
    fn render(&self) -> &'static str {
        "alternate"
    }
}

#[cfg(not(feature = "alternate"))]
pub use Basic as Selected;

#[cfg(feature = "alternate")]
pub use Alternate as Selected;

pub mod unrelated {
    pub fn dispatch() {}
}
