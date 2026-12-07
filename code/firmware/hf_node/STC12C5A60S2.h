#ifndef __STC12C5A60S2_H__
#define __STC12C5A60S2_H__

/*
 * STC12C5A60S2 / STC12C5A16S2 寄存器补充定义
 *
 * Keil C51 未安装 STC 器件支持包时缺这个头文件，工程里 config.h 直接
 * #include <STC12C5A60S2.h> 会报 can't open file，随后 P1、P4 等全部
 * 报 undefined identifier。
 *
 * 本文件只补 REG52.H 未覆盖的部分：P4 口、各口模式寄存器、独立波特率
 * 发生器、ADC 与 P4SW。地址逐条取自 STC12C5A60S2 数据手册的 SFR 表。
 *
 * 0xC2 至 0xC7 的 ISP 系列不在此定义，STC12C5A60S2_EEPROM.c 已用
 * ISP_DATA 等名字自行声明，同一地址重复定义会编译报错。
 */

#include <REG52.H>

/* P4 口与第二功能切换 */
sfr P4     = 0xC0;
sfr P4SW   = 0xBB;

/* 端口模式寄存器，00 准双向，01 强推挽，10 高阻输入，11 开漏 */
sfr P0M1   = 0x93;
sfr P0M0   = 0x94;
sfr P1M1   = 0x91;
sfr P1M0   = 0x92;
sfr P2M1   = 0x95;
sfr P2M0   = 0x96;
sfr P3M1   = 0xB1;
sfr P3M0   = 0xB2;
sfr P4M1   = 0xB3;
sfr P4M0   = 0xB4;

/* 辅助寄存器与独立波特率发生器 */
sfr AUXR   = 0x8E;
sfr AUXR1  = 0xA2;
sfr BRT    = 0x9C;
sfr CLK_DIV = 0x97;

/* ADC 相关，P1ASF 选择参与转换的 P1 引脚 */
sfr P1ASF    = 0x9D;
sfr ADC_CONTR = 0xBC;
sfr ADC_RES   = 0xBD;
sfr ADC_RESL  = 0xBE;

/* 看门狗 */
sfr WDT_CONTR = 0xC1;

#endif
