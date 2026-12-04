pub trait Render {
    fn render(&self) -> &'static str;
}

/// Dispatches through the public trait.
///
/// ```
/// use nav_core::{dispatch, Render};
/// struct Sample;
/// impl Render for Sample {
///     fn render(&self) -> &'static str { "sample" }
/// }
/// assert_eq!(dispatch(&Sample), "sample");
/// ```
pub fn dispatch(value: &impl Render) -> &'static str {
    value.render()
}
