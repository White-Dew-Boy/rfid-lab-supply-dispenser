//#include <reg52.h>
#include "STC12C5A60S2.h"
#include <string.h>
#include <intrins.h>
#include "main.h"
#include "slrc632.h"
#include "iso14443a.h"
#include "iso14443b.h"
#include "iso15693.h" 


//????汾??         
unsigned char code hardmodel[18]  = {"RC632toUSB Ver2.0"};  

bit g_bReceOk;                                              //??????????λ???????
bit g_bReceAA;                                              //???????λ???????AA?????
bit g_bRc632Ok;                                             //RC632??λ???????
bit g_bIblock;


unsigned int idata   g_cReceNum;                                   //???????λ?????????
unsigned int  data g_cCommand;                              //?????????????
unsigned char data g_cSNR[4];                               //M1?????к?
unsigned char g_cIcdevH;                                    //?豸???
unsigned char g_cIcdevL;                                    //?豸???
unsigned char g_cFWI;                                       //
unsigned char idata  g_cCidNad;                                    //
unsigned char idata g_cReceBuf[64];                         //????λ????????????

struct TranSciveBuffer{unsigned char MfCommand;
                       unsigned int  MfLength;
                       unsigned char MfData[64];
                      };
					  
					  

/////////////////////////////////////////////////////////////////////
// 钱包命令原型，实现在文件末尾
/////////////////////////////////////////////////////////////////////
char WalletIsValueBlock(void);
char WalletAuthBlock(void);
void WalletLoadBalance(void);
void WalletStoreAmount(void);
void WalletParseFrame(void);
char WalletOpenBlock(void);
void ComWalletPay(void);
void ComWalletTop(void);
void ComWalletRead(void);
void ComWalletInit(void);
void ComWalletProfile(void);

void delay(unsigned int i)
{
   unsigned char j;
   while(i--) for(j=0;j<200;j++);
}

void BEEP(unsigned char i)
{
    unsigned char k;
	k=i*200;
    sond =  0;
	sond_1 =  0;
	delay(k);
	sond =1;
	sond_1 =1;
   
}

void REDON(void)
{
    //redled =  1;
}

void REDOFF(void)
{
    //redled =  0;
}
void BLUEON(void)
{
    //blueled =  1;
}

void BLUEOFF(void)
{
    //blueled =  0;
}


					  
void main( )
{    
     
     InitializeSystem( );
     Rc632Ready( ); 
     //PcdConfigISOType( 'A' ); 
     BEEP(1);
	 REDON();
	 BLUEOFF();
	 P1M1 = 0x00;
	 P1M0 = 0x07;
     while ( 1 )
     {   
         bianma0 = 0;
		 bianma1 = 0;
		 bianma2 = 0;	      

         if (g_bReceOk)
         {
   
                 g_bReceOk = 0;  
                 RC632_CE=0;   
                 switch(g_cCommand)
                 {
				
					case 0x0101:
                        ComSetBound();               break;
                     case 0x0104:
                        ComGetHardModel();           break;
                     case 0x0108:
                        ComM632PcdConfigISOType();   break;  
                     case 0x010C:
                        ComPcdAntenna();             break; 
                                  
                     case 0x0201:
                        ComRequestA();               break;  
                     case 0x0202:
                        ComAnticoll();               break;        
                     case 0x0203:
                        ComSelect();                 break;
                     case 0x0204:
                        ComHlta();                   break;
                     case 0x0207:
                        ComAuthentication();         break; 
                     case 0x0208:
                        ComM1Read();                 break;
                     case 0x0209:
                        ComM1Write();                break;
                     case 0x020A:
                        ComM1Initval();              break; 
                     case 0x020B:
                        ComM1Readval();              break;
                     case 0x020C:
                        ComM1Decrement();            break;
                     case 0x020D:
                        ComM1Increment();            break;  
                     case 0x020E:
                        ComM1Restore();              break;
                     case 0x020F:
                        ComM1Transfer();             break; 
                     case 0x0210:
                        ComTypeARst();               break; 
                     case 0x0211:
                        ComTypeACOS();               break; 
					case 0x0212:
                        ComUL_PcdAnticoll();         break; 
					case 0x0213:
                        ComUL_PcdWrite();            break;
                     case 0x0301:
                        ComTypeBRst();               break;  
                  // case 0x1E:
                  //      ComAttrib();    break;
                     case 0x0302:
                        ComHltb();                   break;
                     case 0x0303:
                        ComCL_Deselect();            break;    

                     case 0x0401:
                        ComRF020Check();             break; 
                     case 0x0402:
                        ComRF020Read();              break;
                     case 0x0403:
                        ComRF020Write();             break;
                     case 0x0404:
                        ComRF020Lock();              break;
                     case 0x0405:	
                        ComRF020Count();             break;
                     case 0x0406:	
                        ComRF020Deselect();          break;

                     case 0x0501:
                        ComSelectSR();               break;
                     case 0x0502:
                        ComCompletionSR();           break; 
                     case 0x0503:
                        ComReadSR176();              break;  
                     case 0x0504:
                        ComWriteSR176();             break;   
                     case 0x0505:
                        ComProtectSR176();           break;  
                     case 0x0506:
                        ComReadSR4K();               break;  
                     case 0x0507:
                        ComWriteSR4K();              break;      
                     case 0x0508:
                        ComAuthSR4K();               break;  
                     case 0x0509:
                        ComGetUIDSR4K();             break; 
                     case 0x050A:
                        ComProtectSR4K();            break; 

                     case 0x0601:
                        ComWalletPay();              break;
                     case 0x0602:
                        ComWalletTop();              break;
                     case 0x0603:
                        ComWalletRead();             break;
                     case 0x0604:
                        ComWalletInit();             break;
                     case 0x0605:
                        ComWalletProfile();          break;

                     case 0x1000:
                        ComISO15693_Inventory16();   break;
                     case 0x1001:
                        ComISO15693_Inventory();     break;
                     case 0x1002:
                        ComISO15693_Stay_Quiet();    break;
                     case 0x1003:
                        ComISO15693_Select();        break;
                     case 0x1004:
                        ComISO15693_Reset_To_Ready();break;
                     case 0x1005:
                        ComISO15693_Read_sm();       break;
                     case 0x1006:
                        ComISO15693_Write_sm();      break;
                     case 0x1007:
                        ComISO15693_Lock_Block();    break;
                     case 0x1008:
                        ComISO15693_Write_AFI();     break;
                     case 0x1009:
                        ComISO15693_Lock_AFI();      break;
                     case 0x100A:
                        ComISO15693_Write_DSFID();   break;
                     case 0x100B:
                        ComISO15693_Lock_DSFID();    break;
                     case 0x100C:
                        ComISO15693_Get_System_Information();     break;
                     case 0x100D:
                        ComISO15693_Get_Multiple_Block_Security();break;  

                     default:
                        AnswerErr( FAULT11 );         break;
                 }
		     //REDOFF();
	 	     //BLUEON();
             sond =  1;
			 sond_1 =  1;
		     //REDON();
		     //BLUEOFF();
             RC632_CE=1;
             ES = 1;
			 EA=1;
          }
     }
}



/////////////////////////////////////////////////////////////////////
//???????
/////////////////////////////////////////////////////////////////////

void InitializeSystem()
{
    TMOD &= 0x0F;
    TMOD |= 0x21;
    PCON |= 0x80;
    SCON  = 0x50;													    
    TH1 = TL1 = BOUND9600; 
    TR1=1;
    P0 = P1 = P2 = P3 = 0xFF;
    IE |= 0x90;
}


/////////////////////////////////////////////////////////////////////
//?????RC632
/////////////////////////////////////////////////////////////////////
void Rc632Ready()
{
    char status;
    delay(100);
    status = PcdReset();
    if(status != MI_OK)
    {
        delay(10);
        status = PcdReset();
    } 
    if(status != MI_OK)
    {
        delay(10);
        status = PcdReset();
    } 
    if(status == MI_OK)
    {
        g_bRc632Ok = 1;
    }       
}
	
/////////////////////////////////////////////////////////////////////
//?????λ??????????ò?????????
/////////////////////////////////////////////////////////////////////
void ComSetBound()
{
    unsigned char bound = g_cReceBuf[6];
    if (bound > 7)
    {   AnswerErr(FAULT12);    }
    else
    {
    	AnswerCommandOk();
    	TR1 = 0;
         
    	switch(bound)
        {
                 case 0:
                      TH1=TL1=BOUND4800;
                      break;
                 case 1:
                      TH1=TL1=BOUND9600;
                      break;
                 case 2:
                      TH1=TL1=BOUND14400;
                      break;
                 case 3:
                      TH1=TL1=BOUND19200;
                      break;
                 case 4:
                      TH1=TL1=BOUND28800;
                      break;
                 case 5:
                      TH1=TL1=BOUND38400;
                      break;
                 case 6:
                      TH1=TL1=BOUND57600;
                      break;
                 case 7:
                      TH1=TL1=BOUND115200;
                      break;
                 default:
                      break;
        }
    	TR1 = 1;
     }   	
}


/////////////////////////////////////////////////////////////////////
//?????λ?????????????汾??????
/////////////////////////////////////////////////////////////////////
void ComGetHardModel()
{
    memcpy(&g_cReceBuf[0], &hardmodel[0], sizeof(hardmodel));
    AnswerOk(&g_cReceBuf[0], sizeof(hardmodel));
}    

    
/////////////////////////////////////////////////////////////////////
//?????λ???????????RC632Э??????ISO14443A/B??ISO15693
/////////////////////////////////////////////////////////////////////
void ComM632PcdConfigISOType()
{
     if (MI_OK == PcdConfigISOType(g_cReceBuf[6]))
     {    AnswerCommandOk();    }
     else
     {    AnswerErr(-1);   }  
} 
   
/////////////////////////////////////////////////////////////////////
//?????λ???????????????
/////////////////////////////////////////////////////////////////////
void ComPcdAntenna()
{
    char status;
    if (!g_cReceBuf[6])
    {   status = PcdAntennaOff();   }
    else
    {  
        DelayMs(10); 
        status = PcdAntennaOn();
        DelayMs(10);
    }
    if (status == MI_OK)
    {   AnswerCommandOk();    }
    else 
    {   AnswerErr(FAULT10);   }
}    

/////////////////////////////////////////////////////////////////////
//?????λ????????A??????
/////////////////////////////////////////////////////////////////////
void ComRequestA()
{
    unsigned char atq[2];
	char status;
	status = PcdRequest(g_cReceBuf[6], atq);
	if (status != MI_OK)
	{    status = PcdRequest(g_cReceBuf[6], atq);   }
    if (status == MI_OK)
    {    AnswerOk(atq,2);     }
    else
    {    AnswerErr(FAULT20);   }    	
}

/////////////////////////////////////////////////////////////////////
//?????λ???????A???????????
/////////////////////////////////////////////////////////////////////
void ComAnticoll()
{ 
    if (MI_OK == PcdAnticoll(&g_cSNR))
    {    AnswerOk(&g_cSNR,4);  }
    else
    {    AnswerErr(FAULT10);   }    	
}

/////////////////////////////////////////////////////////////////////
//?????λ???????A??????????
/////////////////////////////////////////////////////////////////////
void ComSelect()
{
    if (MI_OK == PcdSelect(&g_cReceBuf[6], &g_cReceBuf[0]))
    {    AnswerOk(&g_cReceBuf[0], 1);      }
    else
    {    AnswerErr(FAULT10);   }    	
}

/////////////////////////////////////////////////////////////////////
//?????λ???????A??????????
/////////////////////////////////////////////////////////////////////
void ComHlta()
{
    if (MI_OK == PcdHalt())
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT10);   }    	
}

/////////////////////////////////////////////////////////////////////
//?????λ???????A????????????
/////////////////////////////////////////////////////////////////////
void ComAuthentication()
{	
    char status = MI_COM_ERR;
    unsigned char *pkeys,*pSNR;
    pkeys = &g_cReceBuf[20];
    pSNR  = &g_cSNR;
    if (MI_OK == ChangeCodeKey(&g_cReceBuf[8],pkeys))                       //?????????
    {    
    	if (MI_OK == PcdAuthKey(pkeys))                                     //?????????RC500FIFO
        {
             status = PcdAuthState(g_cReceBuf[6], g_cReceBuf[7], pSNR);     //??????
        }
    }
    if (status == MI_OK)
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT22);   }
}    

/////////////////////////////////////////////////////////////////////
//?????λ????M1??????
/////////////////////////////////////////////////////////////////////
void ComM1Read()
{
    if (MI_OK == PcdRead(g_cReceBuf[6], &g_cReceBuf[0]))
    {	 AnswerOk(&g_cReceBuf[0], 16);  }
    else
    {    AnswerErr(FAULT23);            }
}

/////////////////////////////////////////////////////////////////////
//?????λ??дM1??????
/////////////////////////////////////////////////////////////////////
void ComM1Write()
{
    if (MI_OK == PcdWrite(g_cReceBuf[6], &g_cReceBuf[7]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??????????????
/////////////////////////////////////////////////////////////////////
void ComM1Initval()
{
    g_cReceBuf[11]=~g_cReceBuf[7];g_cReceBuf[12]=~g_cReceBuf[8];
    g_cReceBuf[13]=~g_cReceBuf[9];g_cReceBuf[14]=~g_cReceBuf[10];
    g_cReceBuf[15]=g_cReceBuf[7];g_cReceBuf[16]=g_cReceBuf[8];
    g_cReceBuf[17]=g_cReceBuf[9];g_cReceBuf[18]=g_cReceBuf[10];
    g_cReceBuf[19]=g_cReceBuf[6];g_cReceBuf[20]=~g_cReceBuf[6];
    g_cReceBuf[21]=g_cReceBuf[6];g_cReceBuf[22]=~g_cReceBuf[6];
    if (MI_OK == PcdWrite(g_cReceBuf[6], &g_cReceBuf[7]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ???????????
/////////////////////////////////////////////////////////////////////
void ComM1Readval()
{
    if (MI_OK == PcdRead(g_cReceBuf[6], &g_cReceBuf[0]))
    {	 AnswerOk(&g_cReceBuf[0], 4);   }
    else
    {    AnswerErr(FAULT23);         }
}

/////////////////////////////////////////////////////////////////////
//?????λ?????????
/////////////////////////////////////////////////////////////////////
void ComM1Decrement()
{
    if (MI_OK == PcdValue(PICC_DECREMENT, g_cReceBuf[6], &g_cReceBuf[7]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}
    
/////////////////////////////////////////////////////////////////////
//?????λ?????????
/////////////////////////////////////////////////////////////////////
void ComM1Increment()
{
    if (MI_OK == PcdValue(PICC_INCREMENT, g_cReceBuf[6], &g_cReceBuf[7]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??M1?????????
/////////////////////////////////////////////////////////////////////
void ComM1Restore()
{
    if (MI_OK == PcdRestore(g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT23);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??M1???????????
/////////////////////////////////////////////////////////////////////
void ComM1Transfer()
{
    if (MI_OK == PcdTransfer(g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??ultra light?????????
/////////////////////////////////////////////////////////////////////
void ComUL_PcdAnticoll()
{
    if (MI_OK == UL_PcdAnticoll(&g_cReceBuf[0]))
    {   AnswerOk(&g_cReceBuf[0], 7);  }
    else
    {   AnswerErr(FAULT10);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??ultra lightд??????
/////////////////////////////////////////////////////////////////////
void ComUL_PcdWrite()
{
    if (MI_OK == UL_PcdWrite(g_cReceBuf[6], &g_cReceBuf[7]))
    {   AnswerCommandOk();   }
    else
    {   AnswerErr(FAULT24);  }    
}







/////////////////////////////////////////////////////////////////////
//?????λ??TYPEA???????λ????
/////////////////////////////////////////////////////////////////////
void ComTypeARst()
{
    unsigned char status,i;
    i = (FSDI << 4) & 0xF0;
    status = PcdRequest(g_cReceBuf[6], &g_cReceBuf[0]);
    
    if (status != MI_OK)
    {   status = PcdRequest(g_cReceBuf[6], &g_cReceBuf[0]);   }

    if (status == MI_OK)
    {   status =  PcdAnticoll(&g_cReceBuf[1]);   }
    
    if (status == MI_OK)
    {   status =  PcdSelect(&g_cReceBuf[1], &g_cReceBuf[6]);   }
    

    if (status == MI_OK)
    {	
        g_cFWI         = 0xff;//g_cReceBuf[8]>>4;
        g_cReceBuf[0] += 4;
        g_cCidNad      = 0;//(g_cReceBuf[9] & 0x03) << 2;
        AnswerOk(&g_cReceBuf[1], g_cReceBuf[0]);
    }
    else
    {   AnswerErr(FAULT21);    }
}   

void ComTypeACOS()
{
    g_cReceBuf[0] -= 5;
    if (MI_OK == MifareProCom(g_cCidNad, g_cFWI, &g_cReceBuf[0], &g_cReceBuf[6]))
    {	AnswerOk(&g_cReceBuf[6], g_cReceBuf[0]);   }
    else
    {   AnswerErr(FAULT10);    }
} 
 
/////////////////////////////////////////////////////////////////////
//?????λ???????λTYPEB??????
/////////////////////////////////////////////////////////////////////
/*
void ComTypeBRst()
{
    unsigned char status;
	
    if ((status = M531PiccRequestB(g_cReceBuf[6], 0, 0, &g_cReceBuf[0])) == MI_OK) 
    {	
    	g_cFWI    = 0xFF;//g_cReceBuf[11] >> 4; 
    	g_cCidNad = 8;//((g_cReceBuf[11]&0x02)<<1) | ((g_cReceBuf[11]&0x01)<<3);
 //       status = M531PiccAttrib(&g_cReceBuf[1], g_cReceBuf[10]&0x0F, &g_cReceBuf[12]);   
  //  }

 //   if (status == MI_OK)		{
       AnswerOk(&g_cReceBuf[0], 12);   }
    else
    {   AnswerErr(FAULT21);    }
}
*/

void ComTypeBRst()
{
    unsigned char status;
	
    if ((status = M531PiccRequestB(g_cReceBuf[6], 0, 0, &g_cReceBuf[0])) == MI_OK) 							 
    {	
    	g_cFWI    = 0xFF;//g_cReceBuf[11] >> 4; 
    	g_cCidNad = 8;//((g_cReceBuf[11]&0x02)<<1) | ((g_cReceBuf[11]&0x01)<<3);
        status = M531PiccAttrib(&g_cReceBuf[1], g_cReceBuf[10]&0x0F, &g_cReceBuf[12]);   
    }

    if (status == MI_OK)
    { 
	if ((status = Get_UID_TypeB(&g_cReceBuf[0])) == MI_OK)  
	AnswerOk(&g_cReceBuf[0], 12);   }
    else
    {   AnswerErr(FAULT21);    }

}	    	
	    	

/////////////////////////////////////////////////////////////////////
//?????λ??HLTB3????
/////////////////////////////////////////////////////////////////////
void ComHltb()
{
    if (MI_OK == M531PiccHltb(&g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT10);   }
	M531PiccAttrib(&g_cReceBuf[1], g_cReceBuf[10]&0x0F, &g_cReceBuf[12]);
} 

/////////////////////////////////////////////////////////////////////
//?????λ??HLTB4????
/////////////////////////////////////////////////////////////////////
void ComCL_Deselect()
{
    if (MI_OK == CL_Deselect(0))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT10);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020????????????
/////////////////////////////////////////////////////////////////////
void ComRF020Check()	
{
    if (MI_OK == At88rf020Check(&g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT22);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020????????
/////////////////////////////////////////////////////////////////////
void ComRF020Read()	
{
    if (MI_OK == At88rf020Read(g_cReceBuf[6], &g_cReceBuf[0]))
    {    AnswerOk(&g_cReceBuf[0],8);   }
    else
    {    AnswerErr(FAULT23);         }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020??д????
/////////////////////////////////////////////////////////////////////
void ComRF020Write()	
{
    if (MI_OK == At88rf020Write(g_cReceBuf[6], &g_cReceBuf[7]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020??LOCK????
/////////////////////////////////////////////////////////////////////
void ComRF020Lock()	
{
    if (MI_OK == At88rf020Lock(&g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020??COUNT????
/////////////////////////////////////////////////////////////////////
void ComRF020Count()	
{
    if (MI_OK == At88rf020Count(&g_cReceBuf[6]))
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT24);   }
}

/////////////////////////////////////////////////////////////////////
//?????λ??AT88RF020??DESELECT????
/////////////////////////////////////////////////////////////////////
void ComRF020Deselect()	
{
    if (MI_OK == At88rf020Deselect())
    {    AnswerCommandOk();    }
    else
    {    AnswerErr(FAULT10);   }
}


/////////////////////////////////////////////////////////////////////
//?????λ??????ST???????
/////////////////////////////////////////////////////////////////////
void ComSelectSR()
{
    if(MI_OK == SelectSR(&g_cReceBuf[0]))
    {    AnswerOk(&g_cReceBuf[0],1);   }
    else
    {    AnswerErr(FAULT20);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SR176????????
/////////////////////////////////////////////////////////////////////
void ComReadSR176()
{
    if (MI_OK == ReadSR176(g_cReceBuf[6], &g_cReceBuf[0]))
    {    AnswerOk(&g_cReceBuf[0],2);   }
    else
    {    AnswerErr(FAULT23);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SR176д??????
/////////////////////////////////////////////////////////////////////
void ComWriteSR176()
{
    char status;
    if((status = WriteSR176(g_cReceBuf[6], &g_cReceBuf[7])) == MI_OK)
    {
        DelayMs(5);
        status = ReadSR176(g_cReceBuf[6], &g_cReceBuf[0]);
        if((status==MI_OK) && (g_cReceBuf[0]==g_cReceBuf[7]) && (g_cReceBuf[1]==g_cReceBuf[8]))
        {   AnswerCommandOk();   }
        else
        {   AnswerErr(FAULT24);  } 
    }
    else
    {    AnswerErr(FAULT24);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SR176??????????
/////////////////////////////////////////////////////////////////////
void ComProtectSR176()
{
    char status;
    if ((status = GetProtSR176(g_cReceBuf[0])) == MI_OK)
    {
        status = ProtectSR176(g_cReceBuf[6]);
        if (status == MI_OK)
        {
             DelayMs(5);
             status = GetProtSR176(g_cReceBuf[1]);
             if ((g_cReceBuf[0]|g_cReceBuf[6]) != g_cReceBuf[1])
    	     {    status = MI_COM_ERR;   }
        }
    }    
    if (status == MI_OK) 
    {   AnswerCommandOk();   }
    else
    {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??SR176??COMPLETION????
/////////////////////////////////////////////////////////////////////
void ComCompletionSR()
{
    if (MI_OK == CompletionSR())
    {    AnswerCommandOk();   }
    else
    {    AnswerErr(FAULT10);  }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SRIX4K????????
/////////////////////////////////////////////////////////////////////
void ComReadSR4K()
{
    if (MI_OK == ReadSR4K(g_cReceBuf[6], &g_cReceBuf[0]))
    {    AnswerOk(&g_cReceBuf[0],4);    }
    else
    {    AnswerErr(FAULT23);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SRIX4Kд??????
/////////////////////////////////////////////////////////////////////
void ComWriteSR4K()
{
    char status;
    if ((status = WriteSR4K(g_cReceBuf[6], &g_cReceBuf[7])) == MI_OK)
    {
        DelayMs(7);
        status = ReadSR4K(g_cReceBuf[6], &g_cReceBuf[0]);
        if ((status==MI_OK) && (g_cReceBuf[0]==g_cReceBuf[7]) && (g_cReceBuf[1]==g_cReceBuf[8])
            && (g_cReceBuf[2]==g_cReceBuf[9]) && (g_cReceBuf[3]==g_cReceBuf[10]))
        {   AnswerCommandOk();   }
        else
        {   AnswerErr(FAULT24);  } 
    }
    else
    {   AnswerErr(FAULT24);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SRIX4K??AUTHENTICATE????
/////////////////////////////////////////////////////////////////////
void ComAuthSR4K()
{
    if (MI_OK == AuthSR4K(&g_cReceBuf[6], &g_cReceBuf[0]))
    {   AnswerOk(&g_cReceBuf[0], 3);  }
    else
    {   AnswerErr(FAULT22);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SRIX4K??UID????
/////////////////////////////////////////////////////////////////////
void ComGetUIDSR4K()
{
    if (MI_OK == GetUIDSR4K(&g_cReceBuf[0]))
    {   AnswerOk(&g_cReceBuf[0], 8);  }
    else
    {   AnswerErr(FAULT23);    }    
}

/////////////////////////////////////////////////////////////////////
//?????λ??SRIX4K??????????
/////////////////////////////////////////////////////////////////////
void ComProtectSR4K()
{
    char status;
    if ((status = ReadSR4K(0xFF, &g_cReceBuf[0])) == MI_OK)
    {
        status = WriteSR4K(0xFF, &g_cReceBuf[6]);
        if (status == MI_OK)
        {
             DelayMs(7);
             status = ReadSR4K(0xFF, &g_cReceBuf[1]);
             if ((g_cReceBuf[0]&g_cReceBuf[6]) != g_cReceBuf[1])
    	     {    status = MI_COM_ERR;   }
        }
    }    
    if (status == MI_OK )
    {   AnswerCommandOk();   }
    else
    {   AnswerErr(FAULT24);  } 
}


/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Inventory????
/////////////////////////////////////////////////////////////////////
void ComISO15693_Inventory16()
{
     if (MI_OK == ISO15693_Inventory16(0x16,0x00,0x00,&g_cReceBuf[0],&g_cReceBuf[0], &g_cReceBuf[1]))
     {   AnswerOk(&g_cReceBuf[1], g_cReceBuf[0]);  }
     else
     {   AnswerErr( FAULT20 );   } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Inventory????
/////////////////////////////////////////////////////////////////////
void ComISO15693_Inventory()
{
     if (MI_OK == ISO15693_Inventory(0x36,0x00,0x00,&g_cReceBuf[0],&g_cReceBuf[0]))
     {   AnswerOk(&g_cReceBuf[0], 9);  }
     else
     {   AnswerErr( FAULT20 );   } 
}
     
/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Stay_Quiet????
/////////////////////////////////////////////////////////////////////
void ComISO15693_Stay_Quiet()
{
     if (MI_OK == ISO15693_Stay_Quiet(0x22, &g_cReceBuf[6])) 
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT10);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Select????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Select()
{
     if (MI_OK == ISO15693_Select(0x22, &g_cReceBuf[6]))
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT10);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Reset_To_Ready????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Reset_To_Ready()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Reset_To_Ready(flags, &g_cReceBuf[7]) )
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT10);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Read????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Read_sm()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Read_sm(flags,&g_cReceBuf[7],g_cReceBuf[15],g_cReceBuf[16],&g_cReceBuf[0],&g_cReceBuf[1])) 
     {   AnswerOk(&g_cReceBuf[1],g_cReceBuf[0]);  }
     else
     {   AnswerErr(FAULT23);    } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Write????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Write_sm()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Write_sm(flags, &g_cReceBuf[7], g_cReceBuf[15], &g_cReceBuf[16]) )
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Lock_Block????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Lock_Block()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Lock_Block(flags, &g_cReceBuf[7], g_cReceBuf[15]))
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Write_AFI????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Write_AFI()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Write_AFI(flags, &g_cReceBuf[7], g_cReceBuf[15])) 
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Lock_AFI????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Lock_AFI()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Lock_AFI(flags, &g_cReceBuf[7]) )
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Write_DSFID????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Write_DSFID()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Write_DSFID(flags, &g_cReceBuf[7], g_cReceBuf[15]) )
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Lock_DSFID????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Lock_DSFID()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Lock_DSFID(flags, &g_cReceBuf[7])) 
     {   AnswerCommandOk();   }
     else
     {   AnswerErr(FAULT24);  } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Get_System_Information????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Get_System_Information()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Get_System_Information(flags, &g_cReceBuf[7], &g_cReceBuf[0], &g_cReceBuf[1])) 
     {   AnswerOk(&g_cReceBuf[1],g_cReceBuf[0]);  }
     else
     {   AnswerErr(FAULT23);   } 
}

/////////////////////////////////////////////////////////////////////
//?????λ??ISO15693_Get_Multiple_Block_Security????
/////////////////////////////////////////////////////////////////////     
void ComISO15693_Get_Multiple_Block_Security()
{
     unsigned char flags = 0x02;
     flags |= g_cReceBuf[6] << 4;
     if (MI_OK == ISO15693_Get_Multiple_Block_Security(flags,&g_cReceBuf[7],g_cReceBuf[15],g_cReceBuf[16],&g_cReceBuf[0],&g_cReceBuf[1])) 
     {   AnswerOk(&g_cReceBuf[1],g_cReceBuf[0]);  }
     else
     {   AnswerErr(FAULT23);  } 
}

/////////////////////////////////////////////////////////////////////
//??????????λ??????????????????
/////////////////////////////////////////////////////////////////////
void AnswerCommandOk()
{    
     unsigned char i,chkdata;
     chkdata = 0;
     
     TI   = 0;                         //?????????          
     SBUF = 0xAA;
     while (!TI);           
     TI   = 0;
     SBUF = 0xBB;
     while (!TI);
     
     TI   = 0;                         //?????????
     SBUF = 0x06;
     while (!TI);           
     TI   = 0;
     SBUF = 0x00; 
     while (!TI);           
          
     TI   = 0;                         //?????豸???
     SBUF = g_cIcdevH;
     while (!TI);
     if (g_cIcdevH == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     TI   = 0; 
     SBUF = g_cIcdevL; 
     while (!TI);
     if (g_cIcdevL == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     
     TI   = 0;                         //??????????                     
     i = (unsigned char)(g_cCommand & 0xFF);
     SBUF = i;
     chkdata ^= i;
     while (!TI);

     TI   = 0;                         //?????????? 
     i = (unsigned char)((g_cCommand >>8) & 0xFF);
     SBUF = i;
     chkdata ^= i;
     while (!TI);

     TI   = 0;                         //????????
     SBUF = 0;
     while (!TI);           
     
     TI   = 0;                         //????Ч????
     chkdata ^= g_cIcdevH^ g_cIcdevL;
     SBUF = chkdata;
     while (!TI);           
     if (chkdata == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     TI = 0;
     ES = 1;
}

/////////////////////////////////////////////////////////////////////
//??????????λ?????????з????????
//input??answerdata = ???????
//       answernum  = ???????
/////////////////////////////////////////////////////////////////////
void AnswerOk(unsigned char *answerdata, unsigned int answernum)
{    
     unsigned char chkdata;
     unsigned int i;
     
     TI   = 0;                         //?????????          
     SBUF = 0xAA;
     while (!TI);           
     TI   = 0;
     SBUF = 0xBB;
     while (!TI);
     
     TI   = 0;                         //????????????????Ч????
     chkdata = (((unsigned char)((answernum + 6) & 0xFF)));
     SBUF = chkdata;
     while (!TI);           
     TI   = 0;
     chkdata = (((unsigned char)(((answernum + 6)>>8) & 0xFF)));
     SBUF = chkdata;
     while (!TI);           
     
     TI   = 0;                         //?????豸???
     SBUF = g_cIcdevH;
     while(!TI);
     if (g_cIcdevH == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     TI   = 0;
     SBUF = g_cIcdevL;
     while(!TI);
     if (g_cIcdevL == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     
     TI   = 0;                         //?????????? 
     i = (unsigned char)(g_cCommand & 0xFF);
	 SBUF = i;
	 chkdata ^= i;
     while (!TI);

	 TI   = 0;                         //?????????? 
     i = (unsigned char)((g_cCommand >>8) & 0xFF);
	 SBUF = i;
	 chkdata ^= i;
     while (!TI);
     
     TI   = 0;                         //????
     SBUF = 0;
     while (!TI);           
     
     chkdata ^= g_cIcdevH ^ g_cIcdevL;
     for (i=0; i<answernum; i++)
     {    
     	  TI   = 0;
     	  chkdata ^= *(answerdata+i);
     	  SBUF = *(answerdata+i);                
          while (!TI);
          if (*(answerdata + i) == 0xAA)
          {
              TI   = 0;
              SBUF = 0;
              while (!TI);
          }
     }
     
     TI   = 0;                         //Ч????
     SBUF = chkdata;
     while(!TI);           
     
     if (chkdata == 0xAA)
     {
         TI=0;
         SBUF=0;
         while (!TI);
     }
     
     TI = 0;
     ES = 1;
}

/////////////////////////////////////////////////////////////////////
//δ??????????λ????????
//input:faultcode = ???????
/////////////////////////////////////////////////////////////////////
void AnswerErr(char faultcode)
{    
     unsigned char i,chkdata;
     chkdata = 0;

     TI   = 0;                         //?????????          
     SBUF = 0xAA;
     while (!TI);           
     TI   = 0;
     SBUF = 0xBB;
     while (!TI);
     
     TI   = 0;                         //?????????
     SBUF = 0x06;
     while (!TI);           
     TI   = 0;
     SBUF = 0x00; 
     while (!TI);           
          
     TI   = 0;                         //?????豸???
     SBUF = g_cIcdevH;
     while (!TI);
     if (g_cIcdevH == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     TI   = 0; 
     SBUF = g_cIcdevL; 
     while (!TI);
     if (g_cIcdevL == 0xAA)
     {
     	TI   = 0;
     	SBUF = 0;
     	while (!TI);
     }
     
     TI   = 0;                         //??????????                     
     i = (unsigned char)(g_cCommand & 0xFF);
	 SBUF = i;
	 chkdata ^= i;
     while (!TI);

	 TI   = 0;                         //?????????? 
     i = (unsigned char)((g_cCommand >>8) & 0xFF);
	 SBUF = i;
	 chkdata ^= i;
     while (!TI);

     TI   = 0;                         //??????????
     SBUF = faultcode;
     while (!TI);              
     
     chkdata = g_cIcdevH ^ g_cIcdevL ^ faultcode;
     TI   = 0;                         //Ч????
     SBUF = chkdata;
     while (!TI);
     
     TI   = 0;
     ES   = 1;
}

/////////////////////////////////////////////////////////////////////
//?????ж????????λ??????
/////////////////////////////////////////////////////////////////////
seri_int () interrupt 4 using 1

{
   unsigned int i,j;
   unsigned char rece_data = SBUF;
   unsigned char verify = 0;
   if (RI)
   {    
       RI = 0;
	   if (g_bReceAA)
	   {  
	       g_bReceAA = 0;
	       switch (rece_data)
	       {    
	     	   case 0x00:
	              break;
	           case 0xBB:
	              g_cReceNum = 0;
	              break;
	           default:
	              i = g_cReceNum;
	              g_cReceBuf[i] = rece_data;
	              break;
	       }
	   }
	   else
	   {    
	       switch (rece_data)
	       {    
	     	   case 0xAA:
	              g_bReceAA = 1;
	           default:
	              i = g_cReceNum++;
	              g_cReceBuf[i] = rece_data;
	              break;
	       }
	   }
	   i = (((unsigned int)(g_cReceBuf[1]<<8)) + (unsigned int)(g_cReceBuf[0]));
	   if ((g_cReceNum == i + 2) && ( i != 0 )) 
       {   
            for (j=1; j<g_cReceNum; j++)
            {   verify ^= g_cReceBuf[j];    }
            if (!verify)
	        {   
	    	    g_bReceOk  = 1;
	    	    g_cCommand = (((unsigned int)(g_cReceBuf[5]<<8)) + (unsigned int)(g_cReceBuf[4]));
	    	    g_bReceAA  = 0;
				sond =  0;
				sond_1=  0;
	    	    ES = 0;
	        }
        }

        if (g_cReceNum >= sizeof(g_cReceBuf))
        {   g_cReceNum=0;   }
    }
    if (TI)
    {	TI = 0;   }
}


void DelayMs(unsigned int _MS)
{
	unsigned char  i=0;
	while(_MS--)
	{
       for(i=0;i<120;i++)
	  {
		 _nop_();_nop_();_nop_();_nop_();
	  
	  }
   }
}
void Delay_50us(unsigned char _50us)
{
    unsigned char i;
	while(_50us--)
	for(i=0;i<25;i++);
}




/////////////////////////////////////////////////////////////////////
// 课程设计新增：电子钱包原子交易
//
// 依据
//   指导书 3.6.6 给出电子钱包四条指令与帧格式，并写明原固件的三处缺陷：
//   减值时余额不足会回绕成 FE FF FF FF，钱反而变多；
//   加值时超过上限会归零；
//   两者都不做回读校验。
//   原固件已有全部底层原语：0x0207 认证、0x0208 读块、0x0209 写块、
//   0x020A 初始化钱包、0x020B 读余额、0x020C 减值、0x020D 加值、
//   0x020F 传输。本段不重写这些原语，只在它们之上补业务约束。
//
// 参数位置沿用原工程约定
//   g_cReceBuf[6]     块号
//   g_cReceBuf[7..10] 金额，低位在前
//   g_cReceBuf[0..15] 读块结果
//
// 内存约束
//   原工程 DATA 段已用满 128 字节，本段所有变量放 idata，
//   函数一律无形式参数、无局部变量，只用下面这组全局工作区。
/////////////////////////////////////////////////////////////////////

#define WALLET_BLOCK      4
#define AUTH_BLOCK        5
#define WALLET_VERSION    0x01

#define FAULT_INSUFFICIENT 25       // 余额不足
#define FAULT_NOTVALUE     26       // 目标块不是值块格式
#define FAULT_VERIFY       27       // 回读与预期不符
#define FAULT_OVERFLOW     28       // 加值后溢出

idata unsigned char  g_cBlockNo;             // 本次操作块号
idata unsigned char  g_cLoop;                // 通用循环量
idata unsigned char  g_cSt;                  // 原语返回状态
idata unsigned long  g_dwAmount;             // 本次操作金额
idata unsigned long  g_dwOld;                // 操作前余额
idata unsigned long  g_dwNew;                // 操作后应有余额
idata unsigned char  g_cKey[6];              // 六字节密钥明文
idata unsigned char  g_cCoded[12];           // 转换为 RC632 的十二字节格式
idata unsigned char  g_cProfile[10];         // 附属信息入参备份

/////////////////////////////////////////////////////////////////////
// 校验 g_cReceBuf[0..15] 是否为合法的 Mifare 值块
//
// 合法值块的四段结构：值、反码、值、块号与反码块号，
// 任何一段不符都不能做值块运算，否则减值结果不可预测。
/////////////////////////////////////////////////////////////////////
char WalletIsValueBlock(void)
{
    for (g_cLoop = 0; g_cLoop < 4; g_cLoop++)
    {
        if (g_cReceBuf[g_cLoop] != (unsigned char)(~g_cReceBuf[g_cLoop + 4])) { return 0; }
        if (g_cReceBuf[g_cLoop] != g_cReceBuf[g_cLoop + 8])                   { return 0; }
    }
    if (g_cReceBuf[12] != g_cBlockNo)                                  { return 0; }
    if (g_cReceBuf[13] != (unsigned char)(~g_cBlockNo))                { return 0; }
    return 1;
}

/////////////////////////////////////////////////////////////////////
// 用出厂密钥 A 认证 g_cBlockNo 所在扇区
//
// 复用 ComAuthentication 的调用链：ChangeCodeKey 做格式转换，
// PcdAuthKey 把十二字节送进 RC632 的 FIFO，PcdAuthState 发起认证。
/////////////////////////////////////////////////////////////////////
char WalletAuthBlock(void)
{
    for (g_cLoop = 0; g_cLoop < 6; g_cLoop++) { g_cKey[g_cLoop] = 0xFF; }

    if (MI_OK != ChangeCodeKey(g_cKey, g_cCoded))       { return MI_AUTHERR; }
    if (MI_OK != PcdAuthKey(g_cCoded))                  { return MI_AUTHERR; }
    return PcdAuthState(PICC_AUTHENT1A, g_cBlockNo, g_cSNR);
}

/////////////////////////////////////////////////////////////////////
// 从 g_cReceBuf[0..3] 取金额到 g_dwOld
/////////////////////////////////////////////////////////////////////
void WalletLoadBalance(void)
{
    g_dwOld  = (unsigned long)g_cReceBuf[0];
    g_dwOld |= ((unsigned long)g_cReceBuf[1] << 8);
    g_dwOld |= ((unsigned long)g_cReceBuf[2] << 16);
    g_dwOld |= ((unsigned long)g_cReceBuf[3] << 24);
}

/////////////////////////////////////////////////////////////////////
// 把 g_dwAmount 写回 g_cReceBuf[0..3]，作为 PcdValue 的入参
/////////////////////////////////////////////////////////////////////
void WalletStoreAmount(void)
{
    g_cReceBuf[0] = (unsigned char)(g_dwAmount & 0xFF);
    g_cReceBuf[1] = (unsigned char)((g_dwAmount >> 8) & 0xFF);
    g_cReceBuf[2] = (unsigned char)((g_dwAmount >> 16) & 0xFF);
    g_cReceBuf[3] = (unsigned char)((g_dwAmount >> 24) & 0xFF);
}

/////////////////////////////////////////////////////////////////////
// 前置步骤：解析帧内块号与金额
// 金额存在 g_cReceBuf[7..10]，先搬到全局，避免读块时被覆盖
/////////////////////////////////////////////////////////////////////
void WalletParseFrame(void)
{
    g_cBlockNo = g_cReceBuf[6];

    g_dwAmount  = (unsigned long)g_cReceBuf[7];
    g_dwAmount |= ((unsigned long)g_cReceBuf[8] << 8);
    g_dwAmount |= ((unsigned long)g_cReceBuf[9] << 16);
    g_dwAmount |= ((unsigned long)g_cReceBuf[10] << 24);
}

/////////////////////////////////////////////////////////////////////
// 认证并读块，成功时 g_cReceBuf[0..15] 是本块内容
/////////////////////////////////////////////////////////////////////
char WalletOpenBlock(void)
{
    g_cSt = WalletAuthBlock();
    if (MI_OK != g_cSt)                        { return FAULT22; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                        { return FAULT23; }

    if (!WalletIsValueBlock())                 { return FAULT_NOTVALUE; }
    return 0;
}

/////////////////////////////////////////////////////////////////////
// 0x0601 原子扣款
//
// 入参 块号 1 字节、金额 4 字节
// 返回 新余额 4 字节
//
// 与原固件 0x020C 的差别在于前置比较与后置回读：
// 先确认块是值块、再确认余额够、减值后回读比对。
// 余额不足直接拒绝，不回绕；回读不符则报故障，由上位机决定重试。
/////////////////////////////////////////////////////////////////////
void ComWalletPay(void)
{
    WalletParseFrame();
    if (g_cBlockNo < 1)                             { AnswerErr(FAULT11); return; }

    g_cSt = WalletOpenBlock();
    if (0 != g_cSt)                                 { AnswerErr(g_cSt); return; }

    WalletLoadBalance();
    if (g_dwOld < g_dwAmount)                       { AnswerErr(FAULT_INSUFFICIENT); return; }
    g_dwNew = g_dwOld - g_dwAmount;

    WalletStoreAmount();
    g_cSt = PcdValue(PICC_DECREMENT, g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    WalletLoadBalance();
    if (g_dwOld != g_dwNew)                         { AnswerErr(FAULT_VERIFY); return; }

    g_cReceBuf[0] = (unsigned char)(g_dwNew & 0xFF);
    g_cReceBuf[1] = (unsigned char)((g_dwNew >> 8) & 0xFF);
    g_cReceBuf[2] = (unsigned char)((g_dwNew >> 16) & 0xFF);
    g_cReceBuf[3] = (unsigned char)((g_dwNew >> 24) & 0xFF);
    AnswerOk(g_cReceBuf, 4);
}

/////////////////////////////////////////////////////////////////////
// 0x0602 原子加值
//
// 入参 块号 1 字节、金额 4 字节
// 返回 新余额 4 字节
//
// 指导书写明原固件加值超过上限会归零。这里先做无符号加法溢出判断，
// 溢出直接拒绝，不写卡。
/////////////////////////////////////////////////////////////////////
void ComWalletTop(void)
{
    WalletParseFrame();
    if (g_cBlockNo < 1)                             { AnswerErr(FAULT11); return; }

    g_cSt = WalletOpenBlock();
    if (0 != g_cSt)                                 { AnswerErr(g_cSt); return; }

    WalletLoadBalance();
    if (g_dwOld > (0xFFFFFFFFUL - g_dwAmount))      { AnswerErr(FAULT_OVERFLOW); return; }
    g_dwNew = g_dwOld + g_dwAmount;

    WalletStoreAmount();
    g_cSt = PcdValue(PICC_INCREMENT, g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    WalletLoadBalance();
    if (g_dwOld != g_dwNew)                         { AnswerErr(FAULT_VERIFY); return; }

    g_cReceBuf[0] = (unsigned char)(g_dwNew & 0xFF);
    g_cReceBuf[1] = (unsigned char)((g_dwNew >> 8) & 0xFF);
    g_cReceBuf[2] = (unsigned char)((g_dwNew >> 16) & 0xFF);
    g_cReceBuf[3] = (unsigned char)((g_dwNew >> 24) & 0xFF);
    AnswerOk(g_cReceBuf, 4);
}

/////////////////////////////////////////////////////////////////////
// 0x0603 读钱包
//
// 入参 块号 1 字节
// 返回 余额 4 字节 + 钱包块 16 字节
//
// 一帧同时给出余额和值块原文，上位机可以自己核对反码是否自洽，
// 不必再发一次读块命令。
/////////////////////////////////////////////////////////////////////
void ComWalletRead(void)
{
    g_cBlockNo = g_cReceBuf[6];
    if (g_cBlockNo < 1)                             { AnswerErr(FAULT11); return; }

    g_cSt = WalletOpenBlock();
    if (0 != g_cSt)                                 { AnswerErr(g_cSt); return; }

    WalletLoadBalance();
    for (g_cLoop = 0; g_cLoop < 4; g_cLoop++)
    {   g_cReceBuf[16 + g_cLoop] = (unsigned char)(g_dwOld >> (8 * g_cLoop));   }

    AnswerOk(g_cReceBuf, 20);
}

/////////////////////////////////////////////////////////////////////
// 0x0604 初始化钱包
//
// 入参 块号 1 字节、初始金额 4 字节
// 返回 无数据
//
// 先用 0x020A 的做法组装值块，再走 PcdWrite。
// 写后回读，确认四段结构自洽且金额等于入参。
/////////////////////////////////////////////////////////////////////
void ComWalletInit(void)
{
    WalletParseFrame();
    if (g_cBlockNo < 1)                             { AnswerErr(FAULT11); return; }
    if (g_dwAmount > 0x7FFFFFFFUL)                  { AnswerErr(FAULT11); return; }

    g_cSt = WalletAuthBlock();
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT22); return; }

    g_cReceBuf[7]  = (unsigned char)(g_dwAmount & 0xFF);
    g_cReceBuf[8]  = (unsigned char)((g_dwAmount >> 8) & 0xFF);
    g_cReceBuf[9]  = (unsigned char)((g_dwAmount >> 16) & 0xFF);
    g_cReceBuf[10] = (unsigned char)((g_dwAmount >> 24) & 0xFF);

    g_cReceBuf[11] = (unsigned char)(~g_cReceBuf[7]);
    g_cReceBuf[12] = (unsigned char)(~g_cReceBuf[8]);
    g_cReceBuf[13] = (unsigned char)(~g_cReceBuf[9]);
    g_cReceBuf[14] = (unsigned char)(~g_cReceBuf[10]);

    g_cReceBuf[15] = g_cReceBuf[7];
    g_cReceBuf[16] = g_cReceBuf[8];
    g_cReceBuf[17] = g_cReceBuf[9];
    g_cReceBuf[18] = g_cReceBuf[10];

    g_cReceBuf[19] = g_cBlockNo;
    g_cReceBuf[20] = (unsigned char)(~g_cBlockNo);
    g_cReceBuf[21] = g_cBlockNo;
    g_cReceBuf[22] = (unsigned char)(~g_cBlockNo);

    g_cSt = PcdWrite(g_cBlockNo, &g_cReceBuf[7]);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    if (!WalletIsValueBlock())                      { AnswerErr(FAULT_VERIFY); return; }
    WalletLoadBalance();
    if (g_dwOld != g_dwAmount)                      { AnswerErr(FAULT_VERIFY); return; }

    AnswerCommandOk();
}

/////////////////////////////////////////////////////////////////////
// 0x0605 写钱包附属信息
//
// 入参 块号 1 字节、权限 1 字节、卡类型 1 字节、工号 8 字节
// 返回 无数据
//
// 附属信息单独占一块，与值块分开，避免值块运算覆盖。
// 入参必须先备份：认证与读块都会改写 g_cReceBuf 的前 16 字节，
// 而入参正好落在 g_cReceBuf[7..16]。
// 写后回读，比对权限与卡类型两个关键字节。
/////////////////////////////////////////////////////////////////////
void ComWalletProfile(void)
{
    g_cBlockNo = g_cReceBuf[6];
    if (g_cBlockNo < 1)                             { AnswerErr(FAULT11); return; }

    for (g_cLoop = 0; g_cLoop < 10; g_cLoop++)
    {   g_cProfile[g_cLoop] = g_cReceBuf[7 + g_cLoop];   }

    g_cSt = WalletAuthBlock();
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT22); return; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT23); return; }

    for (g_cLoop = 0; g_cLoop < 10; g_cLoop++)
    {   g_cReceBuf[g_cLoop] = g_cProfile[g_cLoop];   }
    g_cReceBuf[10] = WALLET_VERSION;
    for (g_cLoop = 11; g_cLoop < 16; g_cLoop++) { g_cReceBuf[g_cLoop] = 0x00; }

    g_cSt = PcdWrite(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    g_cSt = PcdRead(g_cBlockNo, g_cReceBuf);
    if (MI_OK != g_cSt)                             { AnswerErr(FAULT24); return; }

    if ((g_cReceBuf[0] != g_cProfile[0]) || (g_cReceBuf[1] != g_cProfile[1]))
    {   AnswerErr(FAULT_VERIFY);  return;   }

    AnswerCommandOk();
}