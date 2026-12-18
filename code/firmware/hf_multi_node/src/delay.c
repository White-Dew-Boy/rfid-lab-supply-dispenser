#include <intrins.h>
#include "delay.h"

void delay(unsigned int count)
{
    unsigned char j;
    while (count--) {
        for (j = 0; j < 200; ++j) { }
    }
}

void DelayMs(unsigned int count)
{
    unsigned char i;
    while (count--) {
        for (i = 0; i < 120; ++i) {
            _nop_();
            _nop_();
            _nop_();
            _nop_();
        }
    }
}
