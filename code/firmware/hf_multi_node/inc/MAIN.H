#ifndef RFID_HF_MAIN_H
#define RFID_HF_MAIN_H

#include "STC12C5A60S2.h"

sbit RC632_CE = P2^7;
sbit RC632_RST = P3^4;
sbit buzzer = P3^3;
sbit antenna_a = P1^0;
sbit antenna_b = P1^1;
sbit antenna_c = P1^2;
sbit led_first = P4^0;
sbit led_last = P4^4;

#define FAULT10 10  /* Anticollision failed */
#define FAULT11 11  /* Unsupported command */
#define FAULT12 12  /* Invalid parameters */
#define FAULT20 20  /* All attempts reported no tag */
#define FAULT26 26  /* RC632 access timeout */
#define FAULT27 27  /* Invalid ATQA bit count */
#define FAULT28 28  /* Communication error */
#define FAULT29 29  /* Other RF error */

#endif
