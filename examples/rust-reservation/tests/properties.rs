use reservation_fixture::{reserve, ReserveError};

fn check_reference(available: u32, requested: u32) {
    let expected = if requested == 0 {
        Err(ReserveError::ZeroRequest)
    } else if u64::from(requested) > u64::from(available) {
        Err(ReserveError::Insufficient)
    } else {
        Ok((u64::from(available) - u64::from(requested)) as u32)
    };
    assert_eq!(
        reserve(available, requested),
        expected,
        "available={available}, requested={requested}"
    );
}

#[test]
fn boundary_properties() {
    let values = [
        0,
        1,
        2,
        7,
        10,
        65_535,
        65_536,
        65_537,
        u32::MAX - 1,
        u32::MAX,
    ];
    for available in values {
        for requested in values {
            check_reference(available, requested);
        }
    }
}

#[test]
fn generated_properties() {
    // Reproducible dependency-free cases; assertions report the failing inputs.
    let mut seed = 0x0c0d_e012_u32;
    for _ in 0..4096 {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        let available = seed;
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        check_reference(available, seed);
        check_reference(available, available);
        check_reference(available, 0);
    }
}
