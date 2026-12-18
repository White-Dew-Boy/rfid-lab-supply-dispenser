#ifndef RFID_LOCK_CONFIG_H
#define RFID_LOCK_CONFIG_H

#include "STC12C5A60S2.h"

#define MAIN_Fosc 11059200UL
#define BRT_Reload (256 - MAIN_Fosc / 16 / 9600UL)

sbit Relay = P4^0;

#endif
