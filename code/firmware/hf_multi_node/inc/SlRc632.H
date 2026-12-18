#ifndef RFID_RC632_H
#define RFID_RC632_H

#define PCD_IDLE               0x00
#define PCD_TRANSCEIVE         0x1E
#define RegPage                0x00
#define RegCommand             0x01
#define RegFIFOData            0x02
#define RegFIFOLength          0x04
#define RegSecondaryStatus     0x05
#define RegInterruptEn         0x06
#define RegInterruptRq         0x07
#define RegControl             0x09
#define RegErrorFlag           0x0A
#define RegCollpos             0x0B
#define RegBitFraming          0x0F
#define RegTxControl           0x11
#define RegDecoderControl      0x1A
#define RegChannelRedundancy   0x22
#define RegTimerClock          0x2A
#define RegTimerControl        0x2B
#define RegTimerReload         0x2C
#define MI_OK                  0
#define MI_NOTAGERR            (-1)
#define MI_BITCOUNTERR         (-11)
#define MI_COLLERR             (-24)
#define MI_RESETERR            (-25)
#define MI_ACCESSTIMEOUT       (-27)
#define MI_COM_ERR             (-125)

struct TranSciveBuffer {
    unsigned char MfLength;  /* TX bytes on entry, RX bits on return */
    unsigned char MfData[6];
    unsigned char collision;
};

/* InterruptRq, masked ErrorFlag, FIFO length, RxLastBits. */
extern unsigned char rf_diag[4];
char PcdReset(void);
unsigned char ReadRawRC(unsigned char reg);
void WriteRawRC(unsigned char reg, unsigned char value);
void SetBitMask(unsigned char reg, unsigned char mask);
void ClearBitMask(unsigned char reg, unsigned char mask);
char PcdComTransceive(struct TranSciveBuffer *frame);

#endif
