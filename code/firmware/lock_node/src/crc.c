#include "crc.h"

unsigned int cal_crc(unsigned char *snd, unsigned char num)
{
    unsigned char i;
    unsigned int crc = 0xFFFF;
    while (num--) {
        crc ^= *snd++;
        for (i = 0; i < 8; ++i) {
            if (crc & 1) {
                crc = (crc >> 1) ^ 0xA001;
            } else {
                crc >>= 1;
            }
        }
    }
    return crc;
}
