#include "config.h"

uchar 	uart1_wr;		//写指针
uchar 	uart1_rd;		//读指针
uchar 	xdata RX1_Buffer[BUF_LENTH];	//接收缓冲
uchar   xdata mbus_buffer[255];
uchar   xdata mbus_Sendbuf[255];

/* 课程设计新增：开锁参数，存在 EEPROM 扇区 1（0x0200 起）。
   扇区 0（0x0000 起）已有节点地址与传感器缓冲，两者不重叠。
   STC12C5A60S2 每扇区 512 字节，擦 0x0200 不影响 0x0000。
   布局：0 魔数，1 版本，2-3 开锁时长(ms)，4-5 开锁次数 */
#define CFG_BASE      0x0200
#define CFG_LEN       16
#define CFG_MAGIC     0xA5
#define CFG_DEF_MS    2000

uchar xdata cfg_buf[CFG_LEN];
uchar   xdata Crc_buf[2];  //声明存储CRC校验值的高8位及低8位的缓存

uint  Crc_return_data;  //声明CRC校验值
//***************更多功率参数设置可详细参考DATACC1100英文文档中第48-49页的参数表******************
//uchar PaTabel[8] = {0x04 ,0x04 ,0x04 ,0x04 ,0x04 ,0x04 ,0x04 ,0x04};  //-30dBm   功率最小
uchar PaTabel[8] = {0x60 ,0x60 ,0x60 ,0x60 ,0x60 ,0x60 ,0x60 ,0x60};  //0dBm
//uchar PaTabel[8] = {0xC0 ,0xC0 ,0xC0 ,0xC0 ,0xC0 ,0xC0 ,0xC0 ,0xC0};   //10dBm     功率最大
//*****************************************************************************************

uchar devid;
uchar leng =0;
uchar leng_w = 0;
uchar flag;
uchar flag1 = 1;
uchar flag2;
uchar flag3;
uchar i;
uint j;
uint T0_flag = 0;


uchar TxBuf[20]={"www.frotech.com"};	 // 8字节, 如果需要更长的数据包,请正确设置
extern unsigned char xdata Sensor_Data[5];
extern unsigned char xdata BUF[8];  //接收数据缓存区

extern float temp_disp;   //温度显值
extern float humi_disp;   //湿度显值
extern uchar temp_H;        //全局应答变量
extern uchar temp_L;        //全局应答变量

unsigned char code F_Rotation[4]={0x02,0x04,0x08,0x10};//正转表格
unsigned char code B_Rotation[4]={0x10,0x08,0x04,0x02};//反转表格

//led_buffer1[10]为不带小数点的0,1,2,3,4,5,6,7,8,9的真值表
unsigned char xdata led_buffer1[10] = {0x3F,0x06,0x5B,0x4f,0x66,0x6d,0x7d,0x07,0x7f,0x67};
			
//led_buffer2[10]为带小数点的0,1,2,3,4,5,6,7,8,9的真值表
unsigned char xdata led_buffer2[10] = {0xBF,0x86,0xDB,0xCf,0xE6,0xEd,0xFd,0x87,0xFf,0xE7};
unsigned char xdata led_buffer[4];
unsigned char temp1,temp2,temp3 ;
	
bit		B_TI;

void zhudong();
void Read_Sense(void);
void Write_Sense(void);

void cfg_load(void);
void cfg_save(void);
uint cfg_get_ms(void);
uint cfg_get_count(void);
void cfg_inc_count(void);

void Time0_init(void);

void Delay(unsigned int i);



void	main(void)
{
    
	Sensor_SDA = 1;
	GF3658_init();
	uart1_init();

	ADC_CONTR = ADC_360T | ADC_ON;

	EEPROM_read_n(0x0000,mbus_buffer,255);
	cfg_load();
	Uart1_String("www.frotech.com");


	//Time0_init();


 	mbus_buffer[0x50] = 0x1C;
	mbus_buffer[0x54] = 0x0E;
	mbus_buffer[0x55] = 0x08;

	shuchu = 1;
    

	while(flag1)
	{
	     if(mbus_buffer[0x03] == 1)
		 {
		     flag1 = 0;
		 }
	     if(flag == 1)
		 {
		     delay_ms(1);									 
		     uart1_wr = 0;
		     flag = 0;
			 if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x30))
			 {
			     for(i = 0; i < 4; i++)
				 {
			         mbus_buffer[i] = RX1_Buffer[i+2];
				     EEPROM_write_byte(0x0000, mbus_buffer, 255, i, RX1_Buffer[i+2]); 
					 mbus_Sendbuf[i + 2] = mbus_buffer[i];
				 }
				 mbus_Sendbuf[0] = mbus_buffer[1];
				 mbus_Sendbuf[1] = 0x30;
				 for(i = 0; i < 6; i++)
				 {
				      Uart1_TxByte( mbus_Sendbuf[i]);
				 }
			 } 
			 if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x31))
			 {
			    mbus_Sendbuf[0] = mbus_buffer[1];
				mbus_Sendbuf[1] = 0x31;
				for(i = 0; i < 4; i++)
				{
				     mbus_Sendbuf[i + 2] = mbus_buffer[i];
				}
			    for(i = 0; i < 6; i++)
				{
					 Uart1_TxByte( mbus_Sendbuf[i]);
				} 
			 }
			 
		
		 }
		  							 
	}
	 if(mbus_buffer[0x02] == 0x01)
	 {
		 CpuInit();
	     POWER_UP_RESET_CC1100();
	     halRfWriteRfSettings();
	     halSpiWriteBurstReg(CCxxx0_PATABLE, PaTabel, 8);	     
	 }


	shuchu = 0;
	GF3658_init();	/**********本部分在扫描数码管的时候开启**********/
	
	P1M1 = 0x00;	
    P1M0 = 0x08;

	for(i=0;i<50;i++)     
    {
		ETC = 1;
		Delay(2500);
		ETC = 0;
		Delay(2500);
	}

	while(1)
	{










		leng=63;
	    if(mbus_buffer[0x02] == 0x01)
		{
		    
		    leng=63;
		    if(halRfReceivePacket(RX1_Buffer,&leng))
			{
			     
			     delay_ms(50);
			     if(RX1_Buffer[0] == mbus_buffer[0x01])
		         { 
		           if(RX1_Buffer[1] == 0x03)
		           {
		       
                       Read_Sense();
		           }
				   if(RX1_Buffer[1] == 0x10)
		           {
		       			
                        Write_Sense();
		           }
		         }

				 if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x30))
			     {
			         for(i = 0; i < 4; i++)
				     {
			             mbus_buffer[i] = RX1_Buffer[i+2];
						 mbus_Sendbuf[i+2]= mbus_buffer[i];
				         EEPROM_write_byte(0x0000, mbus_buffer, 255, i, RX1_Buffer[i+2]); 
				     }
					 mbus_Sendbuf[1]= 0x30;
			         halRfSendPacket(mbus_Sendbuf, 6);
			        
			     }

				 if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x31))
		         {
				    for(i = 0; i < 4; i++)
				    {
						 mbus_Sendbuf[i+2]= mbus_buffer[i];   
				    }
					mbus_Sendbuf[1]= 0x31;
					//delay_ms(((mbus_buffer[0] & 0xFF))*10);
			        halRfSendPacket(mbus_Sendbuf, 6);
		         }

			}

		    
		}

	    if(flag == 1)
		{
		   delay_ms(3);									 
		   uart1_wr = 0;
		   flag = 0;
		   if(RX1_Buffer[0] == mbus_buffer[0x01])
		   { 
		       if(RX1_Buffer[1] == 0x03)
		       {
		       
                   Read_Sense();
				   
		       }
			   if(RX1_Buffer[1] == 0x10)
			   {
			       
			       Write_Sense();
			   }
		   }
		   if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x30))
		   {
			     for(i = 0; i < 4; i++)
				 {
			         mbus_buffer[i] = RX1_Buffer[i+2];
				     EEPROM_write_byte(0x0000, mbus_buffer, 255, i, RX1_Buffer[i+2]); 
					 mbus_Sendbuf[i + 2] = mbus_buffer[i];
				 }
				 mbus_Sendbuf[0] = 0xFF;
				 mbus_Sendbuf[1] = 0x30;
				 for(i = 0; i < 6; i++)
				 {
				      Uart1_TxByte( mbus_Sendbuf[i]);
				 }
		  }
		   if((RX1_Buffer[0] == 0xFF) && (RX1_Buffer[1] == 0x31))
		   {
			    mbus_Sendbuf[0] = 0xFF;
				mbus_Sendbuf[1] = 0x31;
				for(i = 0; i < 4; i++)
				{
				     mbus_Sendbuf[i + 2] = mbus_buffer[i];
				}
			    for(i = 0; i < 6; i++)
				{
					 Uart1_TxByte( mbus_Sendbuf[i]);
				} 
		   }

		}

	}
}

/*
 * 读配置到 cfg_buf。首次上电或魔数不符时写入默认值。
 */
void cfg_load(void)
{
    uchar i;

    EEPROM_read_n(CFG_BASE, cfg_buf, CFG_LEN);
    if(cfg_buf[0] != CFG_MAGIC)
    {
        for(i = 0; i < CFG_LEN; i++) { cfg_buf[i] = 0x00; }
        cfg_buf[0] = CFG_MAGIC;
        cfg_buf[1] = 0x01;
        cfg_buf[2] = (uchar)(CFG_DEF_MS & 0xFF);
        cfg_buf[3] = (uchar)((CFG_DEF_MS >> 8) & 0xFF);
        cfg_buf[4] = 0x00;
        cfg_buf[5] = 0x00;
        EEPROM_SectorErase(CFG_BASE);
        EEPROM_write_n(CFG_BASE, cfg_buf, CFG_LEN);
    }
}

/*
 * 整块回写，先擦后写，一次扇区操作。
 */
void cfg_save(void)
{
    EEPROM_SectorErase(CFG_BASE);
    EEPROM_write_n(CFG_BASE, cfg_buf, CFG_LEN);
}

/*
 * 开锁保持时长，单位毫秒。为 0 时回落到默认值。
 */
uint cfg_get_ms(void)
{
    uint v;
    v = ((uint)cfg_buf[3] << 8) | (uint)cfg_buf[2];
    if(v == 0) { v = CFG_DEF_MS; }
    return v;
}

/*
 * 开锁次数。
 */
uint cfg_get_count(void)
{
    return ((uint)cfg_buf[5] << 8) | (uint)cfg_buf[4];
}

/*
 * 开锁次数加一后整块回写。
 */
void cfg_inc_count(void)
{
    uint v;
    v = cfg_get_count();
    v++;
    cfg_buf[4] = (uchar)(v & 0xFF);
    cfg_buf[5] = (uchar)((v >> 8) & 0xFF);
    cfg_save();
}

void Write_Sense(void)
{
    bit single_register;

    if (RX1_Buffer[6] > sizeof(RX1_Buffer) - 9)
    {
        return;
    }
    single_register = RX1_Buffer[2] == 0 && RX1_Buffer[4] == 0
                   && RX1_Buffer[5] == 1 && RX1_Buffer[6] == 2;
    leng_w = (RX1_Buffer[6] + 7);
    Crc_return_data=cal_crc(RX1_Buffer, leng_w);  //取得将要发送数据的CRC值
	Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位

	
	if((RX1_Buffer[leng_w] == Crc_buf[1]) && (RX1_Buffer[1 + leng_w] == Crc_buf[0]))
	{	
		
		     //LED显示模块
	         if(RX1_Buffer[0x03] == 0x50)
	         {
	   
                 mbus_buffer[0x50] = RX1_Buffer[0x0A];
		         mbus_buffer[0x54] = RX1_Buffer[0x0B];
		         mbus_buffer[0x55] = RX1_Buffer[0x0C];
				 if(mbus_buffer[0x02] == 0x01)
			     {
			         halRfSendPacket(RX1_Buffer, 15);
			     }
			     else
			     {
			         for(i = 0; i < 15; i++)
		             {             
				         Uart1_TxByte(RX1_Buffer[i]);	
		             }
			     }

	         }

	         /* 课程设计新增：写 0x0080 开锁时长，2 字节，低位在前。
	             全 0 视为非法，回落默认值。 */
	         if(single_register && RX1_Buffer[0x03] == 0x80)
	         {
	             cfg_buf[2] = RX1_Buffer[0x07];
	             cfg_buf[3] = RX1_Buffer[0x08];
	             if((cfg_buf[2] == 0) && (cfg_buf[3] == 0))
	             {
	                 cfg_buf[2] = (uchar)(CFG_DEF_MS & 0xFF);
	                 cfg_buf[3] = (uchar)((CFG_DEF_MS >> 8) & 0xFF);
	             }
	             cfg_save();

	             if(mbus_buffer[0x02] == 0x01)
	             {
	                 halRfSendPacket(RX1_Buffer, 11);
	             }
	             else
	             {
	                 for(i = 0; i < 11; i++)
	                 {
	                     Uart1_TxByte(RX1_Buffer[i]);
	                 }
	             }
	         }

	         /* 课程设计新增：写 0x0081 开锁次数，用于现场清零 */
	         if(single_register && RX1_Buffer[0x03] == 0x81)
	         {
	             cfg_buf[4] = RX1_Buffer[0x07];
	             cfg_buf[5] = RX1_Buffer[0x08];
	             cfg_save();

	             if(mbus_buffer[0x02] == 0x01)
	             {
	                 halRfSendPacket(RX1_Buffer, 11);
	             }
	             else
	             {
	                 for(i = 0; i < 11; i++)
	                 {
	                     Uart1_TxByte(RX1_Buffer[i]);
	                 }
	             }
	         }

			 if(RX1_Buffer[0x03] == 0x4A)
	         {
	   			  

				 if(mbus_buffer[0x02] == 0x01)
			     {
			         halRfSendPacket(RX1_Buffer, 11);
			     }
			     else
			     {
			         for(i = 0; i < 11; i++)
		             {             
				         Uart1_TxByte(RX1_Buffer[i]);	
		             }
			     }


				  
				  P1M1 = 0x00;
				  P1M0 = 0x1E; // 0001 1110
                  if(RX1_Buffer[7] == 0x01)
                  {
                       for(j = 0; j < RX1_Buffer[8]; j++)
                       {
                           for(i=0;i<4;i++)      //4相
                           {
						      
	                          P1=F_Rotation[i];;  //输出对应的相 可以自行换成反转表格
	                           Delay(1800);
	                      }
                       }
                  }
                  
            
                  
                  if(RX1_Buffer[7] == 0x02)
                  {
                       for(j = 0; j < RX1_Buffer[8]; j++)
                       {
                           for(i=0;i<4;i++)      //4相
                           {
	                          P1=B_Rotation[i];  //输出对应的相 可以自行换成反转表格
	                          Delay(3000);  
						
	                       }
                       }
                  }

				  P1 = 0x00;//去掉扭矩，否则电机发热

				  

	         }

		
		   //直流电机模块
	      if(RX1_Buffer[0x03] == 0x48)
	      {
		   	  
	          P4M1 = 0x00;
			  P4M0 = 0x01;

	          if(RX1_Buffer[0x08] == 0x01)
		     {
		        Relay = 1;
			
				
		     }
		     else
		    {
		        Relay = 0;
			
		    }

			
			if(mbus_buffer[0x02] == 0x01)
			{
			    halRfSendPacket(RX1_Buffer, 11);
			}
			else
			{
			    for(i = 0; i < 11; i++)
		        {             
				     Uart1_TxByte(RX1_Buffer[i]);	
		        }
			}
	      }


		  //RGB LED灯蜂鸣器
	      if(RX1_Buffer[0x03] == 0x5A)
	      {
		   	 P1M1 = 0x00;
			 P1M0 = 0x07;      //0000 0111 

			 P2M1 = 0x00;
			 P2M0 = 0x40;

			 if(RX1_Buffer[0x07] == 0x01)
			 {
			     Beer = 1;
			 }
			 else
			 {
			     Beer = 0;
			 }

			 if(RX1_Buffer[0x08] == 0x01)
			 {
			     Rled = 0;
			 }
			 else
			 {
			     Rled = 1;
			 }

			 if(RX1_Buffer[0x09] == 0x01)
			 {
			     Gled = 0;
			 }
			 else
			 {
			     Gled = 1;
			 }

			 if(RX1_Buffer[0x0A] == 0x01)
			 {
			     Bled = 0;
			 }
			 else
			 {
			     Bled = 1;
			 }

			if(mbus_buffer[0x02] == 0x01)
			{
			    halRfSendPacket(RX1_Buffer, 13);
			}
			else
			{
			    for(i = 0; i < 13; i++)
		        {             
				     Uart1_TxByte(RX1_Buffer[i]);	
		        }
		    }
			
	        
	      }

		   //7段数码管显示
	      if(RX1_Buffer[0x03] == 0x5E)
	      {		   	 
			 P1ASF = 0x00;
			 P1M0 = 0x00;
			 P1M1 = 0x00;			  
	         init1620();
			 if((RX1_Buffer[0x07] & 0xF0) > 0x00)
			 {
			     led_buffer[0] = led_buffer1[(RX1_Buffer[0x07] & 0x0F)];
			 }
			 else
			 {
			     led_buffer[0] = led_buffer2[(RX1_Buffer[0x07] & 0x0F)];
			 }

			 if((RX1_Buffer[0x08] & 0xF0) > 0x00)
			 {
			     led_buffer[1] = led_buffer1[(RX1_Buffer[0x08] & 0x0F)];
			 }
			 else
			 {
			     led_buffer[1] = led_buffer2[(RX1_Buffer[0x08] & 0x0F)];
			 }

			 if((RX1_Buffer[0x09] & 0xF0) > 0x00)
			 {
			     led_buffer[2] = led_buffer1[(RX1_Buffer[0x09] & 0x0F)];
			 }
			 else
			 {
			     led_buffer[2] = led_buffer2[(RX1_Buffer[0x09] & 0x0F)];
			 }

			 if((RX1_Buffer[0x0A] & 0xF0) > 0x00)
			 {
			     led_buffer[3] = led_buffer1[(RX1_Buffer[0x0A] & 0x0F)];
			 }
			 else
			 {
			     led_buffer[3] = led_buffer2[(RX1_Buffer[0x0A] & 0x0F)];
			 }

			 display1620(led_buffer[3],led_buffer[2],led_buffer[1],led_buffer[0]);

			if(mbus_buffer[0x02] == 0x01)
			{
			    halRfSendPacket(RX1_Buffer, 13);
			}
			else
			{
			    for(i = 0; i < 13; i++)
		        {             
				     Uart1_TxByte(RX1_Buffer[i]);	
		        }
		    }
	        
	      }


		  //板载LED灯
	      if(RX1_Buffer[0x03] == 0x74)
	      {		   	  
	          P4M1 = 0x00;
			  P4M0 = 0x10;
	         if(RX1_Buffer[0x08] == 0x01)
		     {
		        LED = 1;				
		     }
		     else
		     {
		        LED = 0;			
		     }			
			 if(mbus_buffer[0x02] == 0x01)
			 {
			    halRfSendPacket(RX1_Buffer, 11);
			 }
			 else
			 {
			    for(i = 0; i < 11; i++)
		        {             
				     Uart1_TxByte(RX1_Buffer[i]);	
		        }
			 }
	      }

		  //ETC控制舵机
		  if(RX1_Buffer[0x03] == 0x76)
		  {
		     P1M1 = 0x00; //0000 0000	
             P1M0 = 0x08; //0000 1000

			 if(mbus_buffer[0x02] == 0x01)
			 {
			   halRfSendPacket(RX1_Buffer, 11);
			 }
			 else
			 {
			   for(i = 0; i < 11; i++)
		       {             
				   Uart1_TxByte(RX1_Buffer[i]);	
		       }
			 }

			 if(RX1_Buffer[0x07] == 0x03)
			 {
                    
					for(i=0;i<50;i++)    
                    {
						ETC = 1;
						Delay(489);
						ETC = 0;
						Delay(489);
	                }
					ETC = 1;
					delay_ms(5000);
					delay_ms(5000);				
					for(i=0;i<10;i++)     
                    {
						ETC = 1;
						Delay(2500);
						ETC = 0;
						Delay(2500);
	                }								
			  }
		  }

		  //门禁模块
	      if(single_register && RX1_Buffer[0x03] == 0x78)
	      {
		   	  
			if(mbus_buffer[0x02] == 0x01)
			{
			    halRfSendPacket(RX1_Buffer, 11);
			}
			else
			{
			    for(i = 0; i < 11; i++)
		        {             
				     Uart1_TxByte(RX1_Buffer[i]);	
		        }
			}

	          P4M1 = 0x00;
			  P4M0 = 0x01;
			  Relay =0;
	          if(RX1_Buffer[0x07] == 0x00 && RX1_Buffer[0x08] == 0x01)
		     {
		        Relay = 1;
				/* 课程设计改动：保持时长由寄存器 0x0080 决定。
				   原固件写死 delay_ms(2000)，约 2 秒。
				   delay_ms 形参是 unsigned char，超过 255 会截断，
				   因此按时长分段调用，每段不超过 200 ms。 */
				{
				    uint hold;
				    hold = cfg_get_ms();
				    while(hold > 200)
				    {
				        delay_ms(200);
				        hold -= 200;
				    }
				    if(hold > 0) { delay_ms((uchar)hold); }
				}
				cfg_inc_count();
				Relay = 0;
		     }
		     else
		    {
		        Relay = 0;
			
		    }

			
			
	      }






		
	}
}


void zhudong(void)
{
    if(mbus_buffer[0x01] == 1)
	{
	    if(mbus_buffer[0x04] > 0xFA)
		{
		   mbus_buffer[0x04] = 0x05; 
		}
		
	    while(1)
		{
		    delay_ms(mbus_buffer[0x04]);
			delay_ms(mbus_buffer[0x04]);
		    
		    Read_Sense();
		  



		}
	}
}

void Read_Sense(void)
{
    Crc_return_data=cal_crc(RX1_Buffer, 6);  //取得将要发送数据的CRC值
	Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
	if((RX1_Buffer[6] == Crc_buf[1]) && (RX1_Buffer[7] == Crc_buf[0]))
	{
	    //温湿度传感器
    if(RX1_Buffer[0x03] == 0x14)
	{		   
			   P1ASF = 0x00;
			   P1M0 = 0x00;
			   P1M1 = 0x00;


			   Read_Sensor();            //采集温湿度值
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);  
			   for(i = 0; i < 4; i++)
		       {             
				    mbus_Sendbuf[3 + i] = Sensor_Data[i];	
		       }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			   
			   Crc_return_data=cal_crc(mbus_Sendbuf, 7);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[7]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[8]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 9);
			   }
			   else
			   {
			       for(i = 0; i < 9; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }
			   }
	}
			//加速度传感器
	if(RX1_Buffer[0x03] == 0x18)
	{			//
			   if(devid == 0xE5) //读出的数据为0XE5,表示正确读出器件的ID号	
		       {
			       mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);
		           Multiple_Read_ADXL345();       	//连续读出数据，存储在BUF中
		           for(i=0; i<6; i++)
		           {
		              	 mbus_Sendbuf[i+3] = BUF[i];
		           }
				   mbus_Sendbuf[0] = mbus_buffer[1];  
			       mbus_Sendbuf[1] = 0x03;
			         
			   
			       Crc_return_data=cal_crc(mbus_Sendbuf, 10);  //取得将要发送数据的CRC值
	               Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	               Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			       mbus_Sendbuf[9]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			       mbus_Sendbuf[10]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			       if(mbus_buffer[0x02] == 0x01)
			       { 
			           halRfSendPacket(mbus_Sendbuf, 11);
			       }
			       else
			      {
			           for(i = 0; i < 11; i++)
		               {             
				            Uart1_TxByte(mbus_Sendbuf[i]);	
		               }	
			      }
		       }    
			  
	}
			//磁控检测传感器
	if(RX1_Buffer[0x03] == 0x28)
	{
			  P1M1 = 0x01;	// 0000 0010
			  P1M0 = 0x00; // 0000 0000

			   mbus_Sendbuf[3] = 0x01;
			   mbus_Sendbuf[4] = 0x00;
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);
			   if(P1_0 == 0)
			   {
			       mbus_Sendbuf[4] = 0x01;
			   }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			     
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
			//光敏传感器
	if(RX1_Buffer[0x03] == 0x2A)
	{

			   P1ASF = (1 << ADC_CH1);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(1);	//(P1.1)ADC1转换
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);

			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			     
			  
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
			//红外对射传感器
	if(RX1_Buffer[0x03] == 0x2C)
	{

			   P1ASF = (1 << ADC_CH0);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(0);	//(P1.1)ADC1转换
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);

			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			    
			  
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
			//结露传感器
	if(RX1_Buffer[0x03] == 0x2E)
	{

			   P1ASF = (1 << ADC_CH1);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(1);	//(P1.1)ADC1转换
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);

			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			      
		
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
			//酒精传感器
	if(RX1_Buffer[0x03] == 0x30)
	{

			   P1ASF = (1 << ADC_CH1);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(1);	//(P1.1)ADC1转换
			   
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;

			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
			//振动传感器
	if(RX1_Buffer[0x03] == 0x32)
	{
	           flag3 = 1;
			   while(flag3)
			   {
			       if(P1_0 == 0)
			       {
				       flag3 = 0;
			           mbus_Sendbuf[0] = mbus_buffer[1];  
			           mbus_Sendbuf[1] = 0x03;
			           mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);   
			       
					   mbus_Sendbuf[3] = 0x00;
					   mbus_Sendbuf[4] = 0x01;  
			           Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	                   Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	                   Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			           mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			           mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			           if(mbus_buffer[0x02] == 0x01)
			           {
			               halRfSendPacket(mbus_Sendbuf, 7);
			           }
			           else
			           {
			           for(i = 0; i < 7; i++)
		               {             
				            Uart1_TxByte(mbus_Sendbuf[i]);	
		               }	
			           }
			       }
			  	  
				  
			   }
	}
		
			//烟雾传感器
	if(RX1_Buffer[0x03] == 0x34)
	{

			   P1ASF = (1 << ADC_CH1);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(1);	//(P1.1)ADC1转换
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);

			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			     
			 
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
	//红外反射传感器
	if(RX1_Buffer[0x03] == 0x36)
	{
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = 0x00;
			   mbus_Sendbuf[4] = 0x00;
			   if(P1_0 == 0)
			   {
			       mbus_Sendbuf[4] = 0x01;
			   }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			    
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
	//火焰传感器
	if(RX1_Buffer[0x03] == 0x38)
	{
			   P1M1 = 0x01;	// 0000 0010
			   P1M0 = 0x00; // 0000 0000

			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = 0x00;
			   mbus_Sendbuf[4] = 0x00;
			   if(P1_0 == 0)
			   {
			       mbus_Sendbuf[4] = 0x01;
			   }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			   
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}
	//声音传感器
	if(RX1_Buffer[0x03] == 0x3A)
	{
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);
			   flag3 = 1;
			   while(flag3)
			   {
			       
			       if(P1_0 == 0)
			       {
				       flag3 = 0;
			           mbus_Sendbuf[0] = mbus_buffer[1];  
			           mbus_Sendbuf[1] = 0x03;
			              
			       
					   mbus_Sendbuf[3] = 0x00;
					   mbus_Sendbuf[4] = 0x01;  
			           Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	                   Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	                   Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			           mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			           mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			           if(mbus_buffer[0x02] == 0x01)
			           {
			               halRfSendPacket(mbus_Sendbuf, 7);
			           }
			           else
			           {
			           for(i = 0; i < 7; i++)
		               {             
				            Uart1_TxByte(mbus_Sendbuf[i]);	
		               }	
			           }
			       }
			  	  
				  
			   }
	}

	//人体感应传感器
	if(RX1_Buffer[0x03] == 0x3C)
	{
	           P1M1 = 0x02;	// 0000 0010
			   P1M0 = 0x00; // 0000 0000
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = 0x01;
			   mbus_Sendbuf[4] = 0x00;
			   if(shuchu == 1)
			   {
			       mbus_Sendbuf[4] = 0x01;
			   }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			    
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}

	//应急按钮检测
	if(RX1_Buffer[0x03] == 0x56)
	{
	           P4M1 = 0x02;	// 0000 0010
			   P4M0 = 0x00; // 0000 0000
			   
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
			   mbus_Sendbuf[3] = 0x01;
			   mbus_Sendbuf[4] = 0x00;
			   if(Key == 0)
			   {
			       mbus_Sendbuf[4] = 0x01;
			   }
			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			    
			
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}


	//雨滴检测传感器
	if(RX1_Buffer[0x03] == 0x40)
	{

			   P1ASF = (1 << ADC_CH1);	//STC12C5A16S2系列模拟输入(AD)选择ADC1(P1.1)
			   j = adc10_start(1);	//(P1.1)ADC1转换
			   mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2);
			   mbus_Sendbuf[3] = ((j >> 8) & 0xFF);
			   mbus_Sendbuf[4] = (j & 0xFF);

			   mbus_Sendbuf[0] = mbus_buffer[1];  
			   mbus_Sendbuf[1] = 0x03;
			      
		
			   Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	           Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	           Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
			   mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
			   mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
			   if(mbus_buffer[0x02] == 0x01)
			   {
			       halRfSendPacket(mbus_Sendbuf, 7);
			   }
			   else
			   {
			       for(i = 0; i < 7; i++)
		           {             
				        Uart1_TxByte(mbus_Sendbuf[i]);	
		           }	
			   }
	}

	//压力传感器


	//超声波测距传感器


	//SHT10温湿度模块
	if(RX1_Buffer[0x03] == 0x4C)
	{
	     deal_whole();
	     
         mbus_Sendbuf[2] = (((RX1_Buffer[0x04] * 16) + RX1_Buffer[0x05]) * 2); 
	     mbus_Sendbuf[3] = temp_disp;
		 mbus_Sendbuf[4] = humi_disp;
		 mbus_Sendbuf[0] = mbus_buffer[1];  
		 mbus_Sendbuf[1] = 0x03;
			   
			
		 Crc_return_data=cal_crc(mbus_Sendbuf, 5);  //取得将要发送数据的CRC值
	     Crc_buf[0]=((Crc_return_data >> 8)&0xff);  //取得CRC值的高8位
	     Crc_buf[1]=(Crc_return_data & 0xff);   //取得CRC值的低8位
		 mbus_Sendbuf[5]=Crc_buf[1];  //CRC值低8位赋值给将要发送的数据的倒数第二个字节
		 mbus_Sendbuf[6]=Crc_buf[0];  //CRC值高8位赋值给将要发送的数据的最后一个
		 if(mbus_buffer[0x02] == 0x01)
		 {
			   halRfSendPacket(mbus_Sendbuf, 7);
		 }
		 else
		 {
			   for(i = 0; i < 7; i++)
		       {             
				    Uart1_TxByte(mbus_Sendbuf[i]);	
		       }	
		 }    
	}


   



	         /* 课程设计新增：读 0x0080 起的配置寄存器。
	            应答 6 字节：时长 2、次数 2、版本 2，均为低位在前。 */
	         if(RX1_Buffer[0x02] == 0 && RX1_Buffer[0x03] == 0x80
                    && RX1_Buffer[0x04] == 0 && RX1_Buffer[0x05] == 3)
	         {
	             mbus_Sendbuf[0] = mbus_buffer[1];
	             mbus_Sendbuf[1] = 0x03;
	             mbus_Sendbuf[2] = 0x06;
	             mbus_Sendbuf[3] = cfg_buf[2];
	             mbus_Sendbuf[4] = cfg_buf[3];
	             mbus_Sendbuf[5] = cfg_buf[4];
	             mbus_Sendbuf[6] = cfg_buf[5];
	             mbus_Sendbuf[7] = cfg_buf[1];
	             mbus_Sendbuf[8] = 0x00;

	             Crc_return_data = cal_crc(mbus_Sendbuf, 9);
	             Crc_buf[0] = ((Crc_return_data >> 8) & 0xff);
	             Crc_buf[1] = (Crc_return_data & 0xff);
	             mbus_Sendbuf[9]  = Crc_buf[1];
	             mbus_Sendbuf[10] = Crc_buf[0];

	             if(mbus_buffer[0x02] == 0x01)
	             {
	                 halRfSendPacket(mbus_Sendbuf, 11);
	             }
	             else
	             {
	                 for(i = 0; i < 11; i++)
	                 {
	                     Uart1_TxByte(mbus_Sendbuf[i]);
	                 }
	             }
	         }

	}
}






void	uart1_init(void)
{
	PCON |= 0x80;		//UART0 Double Rate Enable
	SCON = 0x50;		//UART0 set as 10bit , UART0 RX enable
	AUXR |=  0x01;		//UART0 使用BRT
	AUXR |=  0x04;		//BRT set as 1T mode
	BRT = BRT_Reload;
	AUXR |=  0x10;		//start BRT	

	ES  = 1;
	EA = 1;
}

void Uart1_TxByte(unsigned char dat)
{
    B_TI = 0;
	SBUF = dat;
	while(!B_TI);
	B_TI = 0;
}

void Uart1_String(unsigned char code *puts)
{
    for(; *puts != 0; puts++)
	{
        Uart1_TxByte(*puts);

	}
}


/**********************************************/
void UART1_RCV (void) interrupt 4
{
	if(RI)
	{
		RI = 0;
		RX1_Buffer[uart1_wr++] = SBUF;
		flag = 1;
	}

	if(TI)
	{
		TI = 0;
		B_TI = 1;
	}
}

void Time0_init(void)
{
    AUXR = 0x00;
	TMOD = 0x01;
	TL0  = 0x67;
	TH0  = 0xFC;		
	TR0  = 1;
	//ET0  = 1;
	EA   = 1;
}

/*void T0 (void) interrupt 1
{
    TL0  = 0x67;
	TH0  = 0xfC;
    T0_flag++;
	if(T0_flag == 3700)
	{
	    T0_flag = 0;
	}

}*/

void delay_ms(unsigned char ms)
{
    unsigned int i;
	do{
	    i = MAIN_Fosc /1400;
		while(--i);
	}while(--ms);
}

void Delay(unsigned int i)//延时
{
 while(--i);              
}




