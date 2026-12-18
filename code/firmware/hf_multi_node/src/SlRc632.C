#include <absacc.h>
#include "MAIN.H"
#include "SlRc632.H"
#include "delay.h"

#define RC_BASE 0x7F00

unsigned char ReadRawRC(unsigned char reg)
{
    return XBYTE[RC_BASE + reg];
}

void WriteRawRC(unsigned char reg, unsigned char value)
{
    XBYTE[RC_BASE + reg] = value;
}

void SetBitMask(unsigned char reg, unsigned char mask)
{
    WriteRawRC(reg, ReadRawRC(reg) | mask);
}

void ClearBitMask(unsigned char reg, unsigned char mask)
{
    WriteRawRC(reg, ReadRawRC(reg) & ~mask);
}

char PcdReset(void)
{
    unsigned int wait = 3000;
    unsigned char command;

    RC632_CE = 0;
    RC632_RST = 0;
    DelayMs(50);
    RC632_RST = 1;
    DelayMs(5);
    RC632_RST = 0;
    DelayMs(5);

    while (wait && ReadRawRC(RegCommand)) {
        --wait;
    }
    if (!wait) {
        return MI_RESETERR;
    }
    WriteRawRC(RegPage, 0x80);
    do {
        command = ReadRawRC(RegCommand);
        --wait;
    } while (wait && (command & 0x80));
    if (!wait || command) {
        return MI_RESETERR;
    }
    WriteRawRC(RegPage, 0);
    return MI_OK;
}

#define IRQ_TIMER 0x20
#define IRQ_TX    0x10
#define IRQ_RX    0x08
#define IRQ_IDLE  0x04
unsigned char rf_diag[4];

char PcdComTransceive(struct TranSciveBuffer *frame)
{
    unsigned int wait = 0x3500;
    unsigned char i, irq, errors, count, last_bits;
    char status = MI_COM_ERR;

    WriteRawRC(RegPage, 0);
    WriteRawRC(RegInterruptEn, 0x7F);
    WriteRawRC(RegCommand, PCD_IDLE);
    SetBitMask(RegControl, 0x05); /* Stop timer and flush FIFO. */
    /* Timer starts at TX end and stops on first valid bit, not frame end.
       REQA/WUPA: 33 * 128 / 13.56 MHz = 312 us. Keep anticollision timing. */
    WriteRawRC(RegTimerClock, frame->MfLength == 1 ? 0x07 : 0x09);
    WriteRawRC(RegTimerReload, frame->MfLength == 1 ? 0x21 : 0x81);
    WriteRawRC(RegTimerControl, 0x06);
    WriteRawRC(RegInterruptRq, 0x7F);
    WriteRawRC(RegInterruptEn, 0xBD);
    for (i = 0; i < frame->MfLength; ++i) {
        WriteRawRC(RegFIFOData, frame->MfData[i]);
    }
    WriteRawRC(RegCommand, PCD_TRANSCEIVE);
    do {
        irq = ReadRawRC(RegInterruptRq);
        --wait;
    } while (wait && !(irq & (IRQ_TIMER | IRQ_IDLE)));

    irq = ReadRawRC(RegInterruptRq);
    errors = ReadRawRC(RegErrorFlag) & 0x17;
    count = ReadRawRC(RegFIFOLength);
    last_bits = ReadRawRC(RegSecondaryStatus) & 7;
    rf_diag[0] = irq;
    rf_diag[1] = errors;
    rf_diag[2] = count;
    rf_diag[3] = last_bits;
    if (irq & IRQ_TIMER) {
        /* A timeout with partial data or a receive fault is ambiguous. */
        if ((irq & IRQ_TX) && !(irq & IRQ_RX) && !errors && !count) {
            status = MI_NOTAGERR;
        }
    } else if (!(irq & IRQ_IDLE)) {
        status = errors ? MI_COM_ERR : MI_ACCESSTIMEOUT;
    } else if (!(irq & IRQ_TX) || !(irq & IRQ_RX) || !count) {
        status = MI_COM_ERR;
    } else if (!errors || (errors & 1)) {
        if (count > sizeof(frame->MfData)) {
            status = MI_BITCOUNTERR;
        } else {
            frame->MfLength = count * 8;
            if (count && last_bits) {
                frame->MfLength -= 8 - last_bits;
            }
            for (i = 0; i < count; ++i) {
                frame->MfData[i] = ReadRawRC(RegFIFOData);
            }
            if (errors & 1) {
                frame->collision = ReadRawRC(RegCollpos);
                status = MI_COLLERR;
            } else {
                status = MI_OK;
            }
        }
    }
    WriteRawRC(RegInterruptEn, 0x7F);
    SetBitMask(RegControl, 0x04);
    WriteRawRC(RegCommand, PCD_IDLE);
    WriteRawRC(RegInterruptRq, 0x7F);
    return status;
}
