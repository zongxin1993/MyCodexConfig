#pragma once
#include <cstdint>

inline bool reserve(std::uint32_t& available, std::uint32_t amount) {
    if (amount == 0 || amount > available) { return false; }
    available -= amount;
    return true;
}
