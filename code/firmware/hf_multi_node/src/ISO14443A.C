#include "SlRc632.H"
#include "ISO14443A.H"

char PcdRequest(unsigned char req_code, unsigned char *atq)
{
    struct TranSciveBuffer frame;
    char status;

    WriteRawRC(RegChannelRedundancy, 0x03);
    ClearBitMask(RegControl, 0x08);
    WriteRawRC(RegBitFraming, 0x07);
    SetBitMask(RegTxControl, 0x03);
    frame.MfLength = 1;
    frame.MfData[0] = req_code;
    status = PcdComTransceive(&frame);
    if (status != MI_OK) {
        return status;
    }
    if (frame.MfLength != 16) {
        return MI_BITCOUNTERR;
    }
    atq[0] = frame.MfData[0];
    atq[1] = frame.MfData[1];
    return MI_OK;
}

/* Cascade level 1: four UID bytes followed by the block check character. */
char PcdAnticoll(unsigned char *uid)
{
    struct TranSciveBuffer frame;
    unsigned char snr[5] = {0, 0, 0, 0, 0};
    unsigned char position = 0;
    unsigned char i, offset, bits, known;
    unsigned char check = 0;
    char status;

    WriteRawRC(RegDecoderControl, 0x28);
    ClearBitMask(RegControl, 0x08);
    WriteRawRC(RegChannelRedundancy, 0x03);
    do {
        bits = position % 8;
        offset = position / 8;
        known = offset + (bits != 0);
        WriteRawRC(RegBitFraming, (bits << 4) | bits);
        frame.MfData[0] = 0x93;
        frame.MfData[1] = ((offset + 2) << 4) | bits;
        for (i = 0; i < known; ++i) {
            frame.MfData[i + 2] = snr[i];
        }
        frame.MfLength = known + 2;
        status = PcdComTransceive(&frame);
        if (status != MI_OK && status != (char)MI_COLLERR) {
            break;
        }
        if (status == MI_OK && frame.MfLength != (5 - offset) * 8) {
            status = MI_BITCOUNTERR;
            break;
        }
        if (status == (char)MI_COLLERR &&
            (frame.collision <= position || frame.collision > 32 ||
             frame.MfLength < frame.collision - offset * 8)) {
            status = MI_COM_ERR;
            break;
        }
        for (i = offset; i < 5 && (i - offset) * 8 < frame.MfLength; ++i) {
            if (i == offset && bits) {
                snr[i] |= frame.MfData[0];
            } else {
                snr[i] = frame.MfData[i - offset];
            }
        }
        if (status == (char)MI_COLLERR) {
            position = frame.collision;
        }
    } while (status == (char)MI_COLLERR);
    ClearBitMask(RegDecoderControl, 0x20);
    if (status != MI_OK) {
        return status;
    }
    for (i = 0; i < 4; ++i) {
        uid[i] = snr[i];
        check ^= snr[i];
    }
    return check == snr[4] ? MI_OK : MI_COM_ERR;
}
