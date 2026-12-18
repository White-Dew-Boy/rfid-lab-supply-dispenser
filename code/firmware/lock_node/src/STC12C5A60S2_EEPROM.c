#include <intrins.h>
#include "config.h"
#include "EEPROM.h"
sfr ISP_DATA  = 0xC2;
sfr ISP_ADDRH = 0xC3;
sfr ISP_ADDRL = 0xC4;
sfr ISP_CMD   = 0xC5;
sfr ISP_TRIG  = 0xC6;
sfr ISP_CONTR = 0xC7;

/* STC12 at 11.0592 MHz uses the 12 MHz IAP wait setting. */
#define ISP_ENABLE() ISP_CONTR = 0x83
#define ISP_TRIGGER() ISP_TRIG = 0x5A, ISP_TRIG = 0xA5

static void DisableEEPROM(void)
{
    ISP_CONTR = 0;
    ISP_CMD   = 0;
    ISP_TRIG  = 0;
    ISP_ADDRH = 0xff;
    ISP_ADDRL = 0xff;
}

void EEPROM_read_n(unsigned int address, unsigned char *buffer, unsigned char length)
{
    bit enabled = EA;
    EA = 0;
    ISP_ENABLE();
    ISP_CMD = 1;
    do
    {
        ISP_ADDRH = address / 256;
        ISP_ADDRL = address % 256;
        ISP_TRIGGER();
        _nop_();
        *buffer = ISP_DATA;
        address++;
        buffer++;
    } while (--length);

    DisableEEPROM();
    EA = enabled;
}

void EEPROM_SectorErase(unsigned int address)
{
    bit enabled = EA;
    EA = 0;

    ISP_ADDRH = address / 256;
    ISP_ADDRL = address % 256;
    ISP_ENABLE();
    ISP_CMD = 3;
    ISP_TRIGGER();
    DisableEEPROM();
    EA = enabled;
}

void EEPROM_write_n(unsigned int address, unsigned char *buffer, unsigned char length)
{
    bit enabled = EA;
    EA = 0;
    ISP_ENABLE();
    ISP_CMD = 2;
    do
    {
        ISP_ADDRH = address / 256;
        ISP_ADDRL = address % 256;
        ISP_DATA  = *buffer;
        ISP_TRIGGER();
        _nop_();
        address++;
        buffer++;
    } while (--length);

    DisableEEPROM();
    EA = enabled;
}
