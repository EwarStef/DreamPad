#include "../src/partial_frame_buffer.hpp"

#include <array>
#include <cassert>

int main()
{
    using Frame = PartialFrameBuffer<4, 3>;
    {
        Frame writer;
        std::array<uint8_t, 24> front{}, back{};
        const std::array<uint8_t, 16> first{1, 2, 3, 4, 5, 6, 7, 8,
                                           9, 10, 11, 12, 13, 14, 15, 16};
        const std::array<uint8_t, 8> last{17, 18, 19, 20, 21, 22, 23, 24};
        assert(writer.write(back, {0, 0, 3, 1}, first, 8));
        assert(writer.write(back, {0, 2, 3, 2}, last, 8));
        assert(front[0] == 0 && back[23] == 24);
        std::swap(front, back);
        assert(writer.synchronize(back, front));
        assert(front == back && back[0] == 1 && back[23] == 24);
    }
    {
        Frame writer;
        std::array<uint8_t, 24> front{}, back{};
        front.fill(42);
        back = front;
        const std::array<uint8_t, 12> padded{1, 2, 3, 4, 99, 99, 5, 6, 7, 8, 99, 99};
        const std::array<uint8_t, 2> corner{9, 10};
        assert(writer.write(back, {1, 0, 2, 1}, padded, 6));
        assert(writer.write(back, {3, 2, 3, 2}, corner, 2));
        std::swap(front, back);
        assert(writer.synchronize(back, front) && front == back);
        assert(back[0] == 42 && back[2] == 1 && back[10] == 5 && back[16] == 42 && back[22] == 9);
        const std::array<uint8_t, 2> next{11, 12};
        assert(writer.write(back, {0, 2, 0, 2}, next, 2));
        std::swap(front, back);
        assert(writer.synchronize(back, front) && front == back && back[16] == 11 && back[22] == 9);
        back[0] = 77;
        assert(writer.synchronize(back, front) && back[0] == 77);
    }
    {
        Frame writer;
        std::array<uint8_t, 24> front{}, back{};
        const std::array<uint8_t, 4> pixels{1, 2, 3, 4};
        assert(!writer.write(back, {-1, 0, 0, 0}, pixels, 4));
        assert(!writer.write(back, {0, 0, 4, 0}, pixels, 4));
        assert(!writer.write(back, {2, 1, 1, 1}, pixels, 4));
        assert(!writer.write(back, {0, 0, 1, 1}, pixels, 4));
        assert(!writer.write(back, {0, 0, 1, 0}, pixels, 2));
        assert(!writer.write(std::span(back).first(8), {0, 0, 1, 0}, pixels, 4));
        assert(back == front);
        assert(writer.write(back, {0, 0, 1, 0}, pixels, 4));
        std::swap(front, back);
        assert(!writer.synchronize(std::span(back).first(8), front));
        assert(!writer.synchronize(front, front));
        assert(writer.synchronize(back, front) && back == front && back[3] == 4);
    }
}
