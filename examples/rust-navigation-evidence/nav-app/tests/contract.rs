#[test]
fn dispatch_contract() {
    let actual = nav_app::output().1;
    assert!(matches!(actual, "basic" | "alternate"));
}

#[test]
fn profile_specific() {
    assert_eq!(nav_app::output().0, "索引😀");
}
