//÷∏∂®PCDΩ” ’ª∫≥Â÷µ
#ifndef FSDI
#define FSDI 4
#endif
/////////////////////////////////////////////////////////////////////
//89C52Ãÿ ‚ºƒ¥Ê∆˜∂®“Â
/////////////////////////////////////////////////////////////////////
sfr16    RCAP2LH    =    0xCA;
sfr16    T2LH       =    0xCC;

//sfr      CHPENR     =    0xF6;
//sfr      CHPCON     =    0xBF;
//sfr      P4         =    0xD8;
/////////////////////////////////////////////////////////////////////
//∂Àø⁄∂®“Â
/////////////////////////////////////////////////////////////////////
//MFRC500
sbit     RC632_CE   =    P2^7;                   //RC500∆¨—°
sbit     RC632_RST  =    P3^4;                   //RC500ALE
sbit     sond       =    P3^3;
sbit     sond_1     =    P3^3;
sbit     dog        =    P1^7;
//sbit     redled     =    P1^0;
//sbit     blueled    =    P1^1;

sbit     bianma0    =    P1^0;
sbit     bianma1    =    P1^1;
sbit     bianma2    =    P1^2;

sbit     BUSY		=    P0^7;
sbit     LCDRS		=    P2^0;
sbit     LCDRW	 	=    P2^1;
sbit     LCDEN		=    P2^2;
/////////////////////////////////////////////////////////////////////
//RC500µƒEEPROM∂®“Â
/////////////////////////////////////////////////////////////////////
#define  ICDEV_RC500_ADR 0x30
/////////////////////////////////////////////////////////////////////
//—” ±≥£ ˝º∞≤®Ãÿ¬ ∂®“Â
/////////////////////////////////////////////////////////////////////
//#define  OSC_FREQ        22118400L
#define  OSC_FREQ        11059200L

#define  RCAP2_50us      65536L - OSC_FREQ/240417L
#define  RCAP2_1ms       65536L - OSC_FREQ/12021L
#define  RCAP2_10ms      65536L - OSC_FREQ/1200L
#define  TIME0_500us     65536L - OSC_FREQ/48000L
#define  TIME0_10ms      65536L - OSC_FREQ/1200L

#define BOUND115200       256 - (OSC_FREQ/192L)/115200L   // 255
#define BOUND57600        256 - (OSC_FREQ/192L)/57600L    // 254
#define BOUND38400        256 - (OSC_FREQ/192L)/38400L    // 253
#define BOUND28800        256 - (OSC_FREQ/192L)/28800L    // 252
#define BOUND19200        256 - (OSC_FREQ/192L)/19200L    // 250
#define BOUND14400        256 - (OSC_FREQ/192L)/14400L    // 248
#define BOUND9600         256 - (OSC_FREQ/192L)/9600L     // 244
#define BOUND4800         256 - (OSC_FREQ/192L)/9600L     // 
/////////////////////////////////////////////////////////////////////
//∫Õ…œŒªª˙µƒÕ®—∂¥ÌŒÛ¥˙¬Î∂®“Â
/////////////////////////////////////////////////////////////////////
#define  FAULT10  10                                      //Õ®”√¥ÌŒÛ
#define  FAULT11  11                                      //≤ª÷ß≥÷∏√√¸¡Ó
#define  FAULT12  12                                      //√¸¡Ó≤Œ ˝¥Ì
#define  FAULT13  13                                      //Œﬁø®
#define  FAULT14  14                                      //…‰∆µª˘’æÀªµ

#define  FAULT20  20                                      //—∞ø® ß∞
#define  FAULT29  29   /* RF response error */
#define  FAULT21  21                                      //ø®∏¥Œª ß∞‹
#define  FAULT22  22                                      //√‹¬Î—È÷§ ß∞‹
#define  FAULT23  23                                      //∂¡ø® ß∞‹
#define  FAULT24  24                                      //–¥ø® ß∞‹

/////////////////////////////////////////////////////////////////////
//∫Ø ˝‘≠–Õ
/////////////////////////////////////////////////////////////////////
void InitializeSystem();                                   
void Rc632Ready();                                         
void AnswerCommandOk();
void AnswerCommandOk1();
void AnswerOk(unsigned char *answerdata,unsigned int answernum);          
void AnswerErr(char faultcode);                            
void DelayMs(unsigned int j);                                      
void Delay_50us(unsigned char j);                                  

void ComSetBound();
void ComGetHardModel();
void ComM632PcdConfigISOType();
void ComPcdAntenna();
void ComRequestA();
void ComAnticoll();
void ComSelect();
void ComHlta();
void ComAuthentication();
void ComM1Read();
void ComM1Write();
void ComM1Initval();
void ComM1Readval();
void ComM1Decrement();
void ComM1Increment();
void ComM1Restore();
void ComM1Transfer();

void ComTypeARst();
void ComTypeACOS();
void ComTypeBRst();
void ComCL_Deselect();
void ComHltb();
void ComRF020Check();  
void ComRF020Read();  
void ComRF020Write();
void ComRF020Lock();	
void ComRF020Count();	
void ComRF020Deselect();
void ComLight();
void ComSelectSR();     
void ComReadSR176(); 
void ComWriteSR176();
void ComProtectSR176();
void ComCompletionSR();
void ComReadSR4K();  
void ComWriteSR4K();      
void ComAuthSR4K();
void ComGetUIDSR4K();
void ComProtectSR4K();
void ComUL_PcdAnticoll();
void ComUL_PcdWrite();

void ComISO15693_Inventory16();
void ComISO15693_Inventory();
void ComISO15693_Stay_Quiet();
void ComISO15693_Select();
void ComISO15693_Reset_To_Ready();
void ComISO15693_Read_sm();
void ComISO15693_Write_sm();
void ComISO15693_Lock_Block();
void ComISO15693_Write_AFI();
void ComISO15693_Lock_AFI();
void ComISO15693_Write_DSFID();
void ComISO15693_Lock_DSFID();
void ComISO15693_Get_System_Information();
void ComISO15693_Get_Multiple_Block_Security();



