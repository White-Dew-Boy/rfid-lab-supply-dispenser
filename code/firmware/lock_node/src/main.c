/* Node 12: UART / WiFi bridge, Modbus RTU and the lab address command. */
#include "config.h"
#include "EEPROM.h"
#include "crc.h"

#define CFG_BASE 0x0200
#define CFG_MAGIC 0xA5
#define DEFAULT_MS 2000
#define UNLOCK 0x78
#define HOLD_MS 0x80
#define OPEN_COUNT 0x81

/* Preserve the original address block and configuration layout on upgrades. */
static unsigned char xdata node[255];
static unsigned char xdata cfg[16];
static unsigned char request[11];
static volatile unsigned char rx[11];
static volatile unsigned char received;
/* request[] belongs to the UART until the last byte has left SBUF. */
static volatile unsigned char tx_length, tx_next;
static volatile bit start_after_reply;
static volatile bit pulse_done;
static volatile unsigned int remaining_ms;
static volatile unsigned char phase;
static bit count_dirty;

/* Timer 1 mode 2: 11059200 / 12 / 256 = 3600 Hz.
   Accumulate 5/18 ms per overflow without software reload drift. */
void timer1_isr(void) interrupt 3
{
    phase += 5;
    if (phase >= 18) {
        phase -= 18;
        if (--remaining_ms == 0) {
            TR1 = 0;
            Relay = 0;
            pulse_done = 1;
        }
    }
}

void uart_isr(void) interrupt 4
{
    unsigned char value;
    if (RI) {
        RI = 0;
        value = SBUF;
        if (received < sizeof(rx)) {
            rx[received++] = value;
        } else {
            received = sizeof(rx) + 1;
        }
        /* A 4 ms gap ends a frame at 9600 baud. */
        TR0 = 0;
        TH0 = 0xF1;
        TL0 = 0x9A;
        TF0 = 0;
        TR0 = 1;
    }
    if (TI) {
        TI = 0;
        if (tx_next < tx_length) {
            SBUF = request[tx_next++];
        } else {
            tx_length = 0;
            if (start_after_reply) {
                start_after_reply = 0;
                Relay = 1;
                TR1 = 1;
            }
        }
    }
}

static void send_frame(unsigned char length)
{
    tx_next = 1;
    tx_length = length;
    SBUF = request[0];
}

static void save_config(void)
{
    EEPROM_SectorErase(CFG_BASE);
    EEPROM_write_n(CFG_BASE, cfg, sizeof(cfg));
}

static void load_config(void)
{
    EEPROM_read_n(0, node, sizeof(node));
    EEPROM_read_n(CFG_BASE, cfg, sizeof(cfg));
    if (cfg[0] != CFG_MAGIC) {
        cfg[0] = CFG_MAGIC;
        cfg[1] = 1;
        cfg[2] = (unsigned char)DEFAULT_MS;
        cfg[3] = DEFAULT_MS >> 8;
        cfg[4] = cfg[5] = 0;
        save_config();
    }
}

static void schedule_unlock(void)
{
    /* Timer 1 is stopped; the ISR only accesses these after the echo. */
    remaining_ms = ((unsigned int)cfg[3] << 8) | cfg[2];
    if (!remaining_ms) {
        remaining_ms = DEFAULT_MS;
    }
    phase = 0;
    TL1 = 0;
    TF1 = 0;
    start_after_reply = 1;
    send_frame(11);
}

static void address_command(unsigned char length)
{
    unsigned char i;
    if (request[1] == 0x30 && length == 6) {
        if (TR1 || pulse_done) {
            return; /* EEPROM programming masks interrupts. */
        }
        for (i = 0; i < 4; ++i) {
            node[i] = request[i + 2];
        }
        EEPROM_SectorErase(0);
        EEPROM_write_n(0, node, sizeof(node));
    } else if (request[1] == 0x31 && (length == 2 || length == 6)) {
        for (i = 0; i < 4; ++i) {
            request[i + 2] = node[i];
        }
    } else {
        return;
    }
    send_frame(6);
}

static void read_config(void)
{
    unsigned int crc;
    if (request[3] != HOLD_MS || request[5] != 3) {
        return;
    }
    request[2] = 6;
    request[3] = cfg[2];
    request[4] = cfg[3];
    request[5] = cfg[4];
    request[6] = cfg[5];
    request[7] = cfg[1];
    request[8] = 0;
    crc = cal_crc(request, 9);
    request[9] = (unsigned char)crc;
    request[10] = crc >> 8;
    send_frame(11);
}

static void write_register(void)
{
    unsigned int crc;
    if (request[5] != 1 || request[6] != 2) {
        return;
    }
    if (TR1 || pulse_done) {
        /* Modbus exception 06: busy. Do not extend or queue a second pulse. */
        request[1] = 0x90;
        request[2] = 0x06;
        crc = cal_crc(request, 3);
        request[3] = (unsigned char)crc;
        request[4] = crc >> 8;
        send_frame(5);
        return;
    }
    switch (request[3]) {
    case UNLOCK:
        if (request[7] == 0 && request[8] == 1) {
            schedule_unlock();
        }
        return;
    case HOLD_MS:
        cfg[2] = request[7];
        cfg[3] = request[8];
        if (!cfg[2] && !cfg[3]) {
            cfg[2] = (unsigned char)DEFAULT_MS;
            cfg[3] = DEFAULT_MS >> 8;
        }
        break;
    case OPEN_COUNT:
        cfg[4] = request[7];
        cfg[5] = request[8];
        break;
    default:
        return;
    }
    save_config();
    send_frame(11);
}

static void dispatch(unsigned char length)
{
    unsigned int crc;
    if (length < 2 || length > sizeof(request)) {
        return;
    }
    if (request[0] == 0xFF) {
        address_command(length);
        return;
    }
    if (request[0] != node[1] || (length != 8 && length != 11) ||
        request[2] || request[4]) {
        return;
    }
    crc = cal_crc(request, length - 2);
    if (request[length - 2] != (unsigned char)crc || request[length - 1] != (crc >> 8)) {
        return;
    }
    if (request[1] == 0x03 && length == 8) {
        read_config();
    } else if (request[1] == 0x10 && length == 11) {
        write_register();
    }
}

void main(void)
{
    unsigned char length, i;
    Relay = 0;
    TR0 = TR1 = TF0 = TF1 = 0;
    tx_length = tx_next = received = 0;
    start_after_reply = pulse_done = count_dirty = 0;
    P4M1 = 0;
    P4M0 = 1;
    load_config();
    TMOD = 0x21; /* T0: receive gap, T1: 8-bit auto-reload */
    TH1 = TL1 = 0;
    PCON |= 0x80;
    SCON = 0x50;
    AUXR = 0x05;
    BRT = BRT_Reload;
    AUXR |= 0x10;
    ET1 = ES = EA = 1;
    for (;;) {
        if (pulse_done) {
            pulse_done = 0;
            if (++cfg[4] == 0) {
                ++cfg[5];
            }
            count_dirty = 1;
        }
        /* Keep EEPROM operations out of both ISRs and active transfers. */
        if (count_dirty && !TR1 && !tx_length && !received && !RI) {
            save_config();
            count_dirty = 0;
        }
        if (tx_length || !TF0) {
            continue;
        }
        ES = 0;
        if (!TF0) {
            ES = 1;
            continue;
        }
        TR0 = TF0 = 0;
        length = received;
        for (i = 0; i < length && i < sizeof(request); ++i) {
            request[i] = rx[i];
        }
        received = 0;
        ES = 1;
        dispatch(length);
    }
}
