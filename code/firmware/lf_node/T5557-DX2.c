/*
 * Node 4, based on the LF reader from training experiment 1.
 * UART request FF FF 0A returns five EM4100 ID bytes or a single FF.
 */
#include "STC12C5A60S2.h"

#define BAUD_9600 0xDC
#define READ_ID 0x0A
#define READ_ATTEMPTS 100
#define EDGE_WAIT 707
#define HALF_MIN 165
#define HALF_MAX 307
#define FULL_MIN 401
#define FULL_MAX 543

sbit POWER = P1^7;
sbit BEEP = P0^5;
sbit LED = P0^4;
sbit MOD = P0^3;
sbit DEMOD_OUT = P0^2;
sbit SHD = P0^1;

static unsigned char id_buffer[11];
static unsigned char header_bytes;
static volatile bit read_pending;
static bit demod_level;

static void delay_8us(unsigned char count)
{
    unsigned char i;
    do {
        for (i = 19; i > 0; --i) { }
    } while (count--);
}

static void delay_ms(unsigned char count)
{
    while (count--) {
        delay_8us(125);
    }
}

static void uart_init(void)
{
    /* Timer 1 uses 12T and mode 1 for measuring demodulator edges. */
    TMOD = 0x12;
    PCON &= 0x7F;
    SCON = 0x50;
    BRT = BAUD_9600;
    AUXR = 0x95;
    IE = 0x90;
}

static void uart_send(unsigned char value)
{
    SBUF = value;
    while (!TI) { }
    TI = 0;
}

static unsigned char read_edge(void)
{
    unsigned int wait = EDGE_WAIT;
    unsigned int ticks;

    TL1 = TH1 = 0;
    TR1 = 1;
    while (--wait) {
        if (demod_level != DEMOD_OUT) {
            break;
        }
    }
    TR1 = 0;
    if (!wait) {
        return 0;
    }

    demod_level = DEMOD_OUT;
    ticks = ((unsigned int)TH1 << 8) | TL1;
    if (ticks >= FULL_MIN && ticks <= FULL_MAX) {
        return 1;
    }
    if (ticks >= HALF_MIN && ticks <= HALF_MAX) {
        return 2;
    }
    return 0;
}

static unsigned char read_bit(void)
{
    switch (read_edge()) {
    case 1:
        return !demod_level;
    case 2:
        if (read_edge() == 2) {
            return !demod_level;
        }
        break;
    }
    return 2;
}

static bit read_card_id(void)
{
    unsigned char row, col, value, parity, column_parity = 0;

    demod_level = DEMOD_OUT;
    for (row = 0; row < 9; ++row) {
        if (read_bit() != 1) {
            return 0;
        }
    }
    for (row = 0; row < 11; ++row) {
        id_buffer[row] = 0;
        for (col = 0; col < 5; ++col) {
            value = read_bit();
            if (value > 1) {
                return 0;
            }
            id_buffer[row] = (id_buffer[row] << 1) | (value << 3);
        }
    }

    /* Four data bits occupy bits 7..4. Parity or stop uses bit 3. */
    if ((id_buffer[10] & 0x08) != 0) {
        return 0;
    }
    for (row = 0; row < 10; ++row) {
        parity = id_buffer[row] >> 3;
        parity ^= parity >> 4;
        parity ^= parity >> 2;
        parity ^= parity >> 1;
        if (parity & 1) {
            return 0;
        }
        column_parity ^= id_buffer[row] >> 4;
    }
    if (column_parity != (id_buffer[10] >> 4)) {
        return 0;
    }
    for (row = 0; row < 5; ++row) {
        id_buffer[row] = (id_buffer[row * 2] & 0xF0) |
                         (id_buffer[row * 2 + 1] >> 4);
    }
    return 1;
}

static void reply_card_id(void)
{
    unsigned char attempt, i;
    for (attempt = 0; attempt < READ_ATTEMPTS; ++attempt) {
        if (read_card_id()) {
            for (i = 0; i < 5; ++i) {
                uart_send(id_buffer[i]);
            }
            return;
        }
    }
    uart_send(0xFF);
}

void uart_isr(void) interrupt 4 using 1
{
    unsigned char value;
    if (!RI) {
        return;
    }
    value = SBUF;
    RI = 0;
    if (value == 0xFF) {
        if (header_bytes < 2) {
            ++header_bytes;
        }
        return;
    }
    if (header_bytes == 2 && value == READ_ID) {
        REN = 0;
        read_pending = 1;
    }
    header_bytes = 0;
}

void main(void)
{
    P0M1 &= 0xCF;
    P0M0 |= 0x30;
    POWER = 1;
    SHD = 1;
    LED = 0;
    BEEP = 1;
    delay_ms(250);
    BEEP = 0;
    MOD = 0;
    SHD = 0;
    delay_ms(250);
    LED = 1;
    uart_init();

    while (1) {
        if (read_pending) {
            ES = 0;
            BEEP = 1;
            reply_card_id();
            BEEP = 0;
            read_pending = 0;
            REN = 1;
            ES = 1;
        }
    }
}
