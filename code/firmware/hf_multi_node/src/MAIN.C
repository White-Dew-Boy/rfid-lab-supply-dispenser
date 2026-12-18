#include "MAIN.H"
#include "SlRc632.H"
#include "ISO14443A.H"
#include "delay.h"

#define REQUEST_A  0x0201
#define ANTICOLL_A 0x0202
#define ANT_SELECT 0x11FF
#define RF_ATTEMPTS 4

/* Supported requests are 9 or 10 bytes, with no escaped fields. */
static volatile unsigned char rx[10];
static volatile unsigned char received;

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
        /* End of frame after 4 ms of silence at 9600 baud, 11.0592 MHz / 12. */
        TR0 = 0;
        TH0 = 0xF1;
        TL0 = 0x9A;
        TF0 = 0;
        TR0 = 1;
    }
    TI = 0;
}

static void send_byte(unsigned char value)
{
    TI = 0;
    SBUF = value;
    while (!TI) { }
    TI = 0;
}

static void reply(unsigned char status, unsigned char *payload, unsigned char length)
{
    unsigned char i;
    unsigned char checksum = status && !length ? status : (rx[6] ^ rx[7] ^ status);
    send_byte(0xAA);
    send_byte(0xBB);
    send_byte(length + 6);
    send_byte(0);
    send_byte(0);
    send_byte(0);
    send_byte(rx[6]);
    send_byte(rx[7]);
    send_byte(status);
    for (i = 0; i < length; ++i) {
        checksum ^= payload[i];
        send_byte(payload[i]);
        if (payload[i] == 0xAA) {
            send_byte(0);
        }
    }
    send_byte(checksum);
}

static void select_antenna(unsigned char channel)
{
    unsigned char index = channel - 1;
    antenna_a = (index & 4) != 0;
    antenna_b = (index & 2) != 0;
    antenna_c = (index & 1) != 0;
    led_first = channel == 1;
    led_last = channel == 8;
    P2 &= 0xC0;
    if (channel >= 2 && channel <= 7) {
        P2 |= 1 << (channel - 2);
    }
}

static void ComRequestA(void)
{
    unsigned char atq[2];
    unsigned char attempt;
    unsigned char fault = FAULT20;
    unsigned char diag[4];
    unsigned char i;
    char status;

    /* A later no-tag result must never hide an earlier RF error. */
    for (attempt = 0; attempt < RF_ATTEMPTS; ++attempt) {
        status = PcdRequest(rx[8], atq);
        if (status == MI_OK) {
            reply(0, atq, 2);
            return;
        }
        if (status == (char)MI_NOTAGERR) {
            continue;
        }
        for (i = 0; i < sizeof(diag); ++i) {
            diag[i] = rf_diag[i];
        }
        if (status == (char)MI_BITCOUNTERR) {
            fault = FAULT27;
        } else if (status == (char)MI_ACCESSTIMEOUT) {
            fault = FAULT26;
        } else if (status == (char)MI_COM_ERR) {
            fault = FAULT28;
        } else {
            fault = FAULT29;
        }
    }
    reply(fault, diag, fault == FAULT20 ? 0 : sizeof(diag));
}

static void dispatch(void)
{
    unsigned char uid[4];
    unsigned char i;
    unsigned char checksum = 0;
    unsigned int command;

    if (received < 9 || received > sizeof(rx) || rx[0] != 0xAA || rx[1] != 0xBB) {
        return;
    }
    for (i = 6; i < received; ++i) {
        checksum ^= rx[i];
    }
    if (rx[2] != received - 4 || rx[3] || rx[4] || rx[5] || checksum) {
        reply(FAULT12, 0, 0);
        return;
    }
    command = ((unsigned int)rx[7] << 8) | rx[6];
    switch (command) {
    case ANT_SELECT:
        if (received != 10 || rx[8] < 1 || rx[8] > 8) {
            reply(FAULT12, 0, 0);
            return;
        }
        select_antenna(rx[8]);
        for (i = 0; i < received; ++i) {
            send_byte(rx[i]);
        }
        break;
    case REQUEST_A:
        if (received == 10 && (rx[8] == 0x52 || rx[8] == 0x26)) {
            ComRequestA();
        } else {
            reply(FAULT12, 0, 0);
        }
        break;
    case ANTICOLL_A:
        if (received != 9) {
            reply(FAULT12, 0, 0);
        } else if (PcdAnticoll(uid) == MI_OK) {
            reply(0, uid, 4);
        } else {
            reply(FAULT10, 0, 0);
        }
        break;
    default:
        reply(FAULT11, 0, 0);
    }
}

void main(void)
{
    unsigned char attempt;
    TMOD = 0x21;
    PCON |= 0x80;
    SCON = 0x50;
    TH1 = TL1 = 256 - (11059200L / 192L) / 9600L;
    TR1 = 1;
    P0 = P1 = P2 = P3 = 0xFF;
    P1M1 = 0;
    P1M0 = 0x07;
    P3M1 = 0;
    P3M0 = 0x08;
    buzzer = 0;
    P2M1 = P4M1 = 0;
    P2M0 = 0x3F;
    P4M0 = 0x11;
    select_antenna(1);
    delay(100);
    for (attempt = 0; attempt < 3; ++attempt) {
        if (PcdReset() == MI_OK) {
            break;
        }
        delay(10);
    }
    RC632_CE = 1;
    EA = ES = 1;
    for (;;) {
        if (TF0) {
            ES = 0;
            if (TF0) {
                TR0 = TF0 = 0;
                RC632_CE = 0;
                dispatch();
                RC632_CE = 1;
                received = 0;
            }
            ES = 1;
        }
    }
}
