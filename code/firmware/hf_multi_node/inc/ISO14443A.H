#ifndef RFID_ISO14443A_H
#define RFID_ISO14443A_H

char PcdRequest(unsigned char req_code, unsigned char *atq);
char PcdAnticoll(unsigned char *uid);

#endif
