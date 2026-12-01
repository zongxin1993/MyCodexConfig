#include "reservation.hpp"
#include <cstdint>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>

static void check(bool value, const std::string& message) {
    if (!value) { throw std::runtime_error("CHECK failed: " + message); }
}

static void example(std::uint32_t available, std::uint32_t amount,
                    bool accepted, std::uint32_t remaining, const char* name) {
    const auto result = reserve(available, amount);
    check(result == accepted, std::string(name) + " decision");
    check(available == remaining, std::string(name) + " balance");
}

int main() {
    try {
        constexpr auto max = std::numeric_limits<std::uint32_t>::max();
        example(10, 3, true, 7, "positive");
        example(10, 0, false, 10, "zero");
        example(2, 3, false, 2, "insufficient");
        example(3, 3, true, 0, "exact");
        example(max, max, true, 0, "maximum exact");
        example(max, 1, true, max - 1, "maximum balance");
        example(0, max, false, 0, "maximum rejection");
        // A wider-domain subtraction oracle detects insufficient funds by
        // an out-of-domain remainder, independently of the uint32_t guard.
        constexpr std::uint32_t seed = 0x6d794331U;
        std::mt19937 random(seed);
        for (unsigned int i = 0; i < 10000; ++i) {
            const auto initial = static_cast<std::uint32_t>(random());
            const auto amount = static_cast<std::uint32_t>(random());
            auto actual = initial;
            const auto wide_balance = static_cast<std::uint64_t>(initial);
            const auto wide_amount = static_cast<std::uint64_t>(amount);
            const auto difference = wide_balance - wide_amount;
            const bool expected = wide_amount != 0 && difference <= max;
            const auto remaining = expected ? difference : wide_balance;
            const auto accepted = reserve(actual, amount);
            const auto context = "seed=" + std::to_string(seed) + " case=" + std::to_string(i);
            check(accepted == expected, context + " decision");
            check(static_cast<std::uint64_t>(actual) == remaining, context + " balance");
        }
        std::cout << "7 boundary cases and 10000 generated cases passed; seed=" << seed << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
