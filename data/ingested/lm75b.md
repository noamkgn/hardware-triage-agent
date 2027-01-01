<!-- page: 1 -->

# **LM75B** 

**Digital temperature sensor and thermal watchdog Rev. 6.1 — 6 February 2015 Product data sheet** 

## **1. General description** 

The LM75B is a temperature-to-digital converter using an on-chip band gap temperature sensor and Sigma-Delta A-to-D conversion technique with an overtemperature detection output. The LM75B contains a number of data registers: Configuration register (Conf) to store the device settings such as device operation mode, OS operation mode, OS polarity and OS fault queue as described in Section 7 “Functional description”; temperature register (Temp) to store the digital temp reading, and set-point registers (Tos and Thyst) to store programmable overtemperature shutdown and hysteresis limits, that can be communicated by a controller via the 2-wire serial I<sup>2</sup> C-bus interface. The device also includes an open-drain output (OS) which becomes active when the temperature exceeds the programmed limits. There are three selectable logic address pins so that eight devices can be connected on the same bus without address conflict. 

The LM75B can be configured for different operation conditions. It can be set in normal mode to periodically monitor the ambient temperature, or in shutdown mode to minimize power consumption. The OS output operates in either of two selectable modes: OS comparator mode or OS interrupt mode. Its active state can be selected as either HIGH or LOW. The fault queue that defines the number of consecutive faults in order to activate the OS output is programmable as well as the set-point limits. 

The temperature register always stores an 11-bit two’s complement data giving a temperature resolution of 0.125 C. This high temperature resolution is particularly useful in applications of measuring precisely the thermal drift or runaway. When the LM75B is accessed the conversion in process is not interrupted (that is, the I<sup>2</sup> C-bus section is totally independent of the Sigma-Delta converter section) and accessing the LM75B continuously without waiting at least one conversion time between communications will not prevent the device from updating the Temp register with a new conversion result. The new conversion result will be available immediately after the Temp register is updated. 

The LM75B powers up in the normal operation mode with the OS in comparator mode, temperature threshold of 80 C and hysteresis of 75 C, so that it can be used as a stand-alone thermostat with those pre-defined temperature set points. 

## **2. Features and benefits** 

- Pin-for-pin replacement for industry standard LM75 and LM75A and offers improved temperature resolution of 0.125 C and specification of a single part over power supply range from 2.8 V to 5.5 V 

- I<sup>2</sup> C-bus interface with up to 8 devices on the same bus 

- Power supply range from 2.8 V to 5.5 V 

- Temperatures range from 55 C to +125 C

<!-- page: 2 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

- Frequency range 20 Hz to 400 kHz with bus fault time-out to prevent hanging up the bus 

- 11-bit ADC that offers a temperature resolution of 0.125 C 

- Temperature accuracy of: 

   - 2 C from 25 C to +100 C 

   - 3 C from 55 C to +125 C 

- Programmable temperature threshold and hysteresis set points 

- Supply current of 1.0 A in shutdown mode for power conservation 

- Stand-alone operation as thermostat at power-up 

- ESD protection exceeds 4500 V HBM per JESD22-A114 and 1000 V CDM per JESD22-C101 

- Latch-up testing is done to JEDEC Standard JESD78 which exceeds 100 mA 

- Small 8-pin package types: SO8, TSSOP8, 3 mm  2 mm XSON8U, and 2 mm  3 mm HWSON8 

## **3. Applications** 

- System thermal management 

- Personal computers 

- Electronics equipment 

- Industrial controllers 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**2 of 37**

<!-- page: 3 -->
<!-- extractor: pypdf -->

LM75B All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved.
Product data sheet Rev. 6.1 — 6 February 2015 3 of 37
NXP Semiconductors LM75B
Digital temperature sensor and thermal watchdog
4. Ordering information
 
[1] LM75BGD cannot be production cold temperature tested because of manufacturing process constraints. Although no LM75BGD 
complaints have been noted, NXP recommends consideration/use of the LM75BTP instead of the LM75BGD in operating environments 
of less than 0 °C.
4.1 Ordering options
 
Table 1. Ordering information
Type 
number
Topside 
mark
Package
Name Description Version
LM75BD LM75BD SO8 plastic small outline package; 8 leads; body width 3.9 mm SOT96-1
LM75BDP LM75B TSSOP8 plastic thin shrink small outline package; 8 leads; body width 3 mm SOT505-1
LM75BGD[1] 75B XSON8U plastic extremely thin small outline package; no leads; 8 terminals; 
UTLP based; body 3 × 2 × 0.5 mm
SOT996-2
LM75BTP M75 HWSON8 plastic thermal enhanced very very thin small outline package; 
no leads; 8 terminals, 2 × 3 × 0.8 mm
SOT1069-2
Table 2. Ordering options
Type number Orderable 
part number
Package Packing method Minimum 
order 
quantity
Temperature
LM75BD LM75BD,112 SO8 Standard marking * IC’s tube -
DSC bulk pack
2000 Tamb = 55 °C to +125 °C
LM75BD,118 SO8 Reel 13” Q1/T1 
*Standard mark SMD
2500 Tamb = 55 °C to +125 °C
LM75BDP LM75BDP,118 TSSOP8 Reel 13” Q1/T1 
*Standard mark SMD
2500 Tamb = 55 °C to +125 °C
LM75BGD LM75BGD,125 XSON8U Reel 7” Q3/T4 *Standard mark 3000 Tamb = 55 °C to +125 °C
LM75BTP LM75BTP,147 HWSON8 Reel 7” Q2/T3 *Standard mark 4000 Tamb = 55 °C to +125 °C

<!-- page: 4 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **5. Block diagram** 



<!-- Start of picture text -->
VCC<br>LM75B<br>BIAS POINTER CONFIGURATION<br>REFERENCE REGISTER REGISTER<br>TEMPERATURE<br>BAND GAP COUNTER REGISTER<br>TEMP SENSOR 11-BIT<br>SIGMA-DELTA<br>A-to-D TIMER TOS<br>CONVERTER REGISTER<br>OSCILLATOR<br>COMPARATOR/ THYST<br>INTERRUPT REGISTER<br>POWER-ON<br>RESET OS<br>LOGIC CONTROL AND INTERFACE<br>002aad453<br>A2 A1 A0 SCL SDA GND<br><!-- End of picture text -->

**Fig 1. Block diagram of LM75B** 

## **6. Pinning information** 

### **6.1 Pinning** 



<!-- Start of picture text -->
SDA 1 8 VCC<br>SDA 1 8 VCC<br>SCL 2 7 A0<br>SCL 2 7 A0<br>LM75BD LM75BDP<br>OS 3 6 A1 OS 3 6 A1<br>GND 4 5 A2 GND 4 5 A2<br>002aad454 002aad455<br>Fig 2. Pin configuration for SO8 Fig 3. Pin configuration for TSSOP8<br>terminal 1<br>SDA 1 8 VCC index area<br>SDA 1 8 VCC<br>SCL 2 7 A0<br>LM75BGD SCL 2 7 A0<br>OS 3 6 A1 LM75BTP<br>OS 3 6 A1<br>GND 4 5 A2<br>GND 4 5 A2<br>002aae234<br>002aag155<br>Transparent top view Transparent top view<br><!-- End of picture text -->

**Fig 4. Pin configuration for XSON8U Fig 5. Pin configuration for HWSON8** 

<u>provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers.</u> © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 4 of 37** 

All information provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers. 

LM75B 

**Product data sheet**

<!-- page: 5 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

### **6.2 Pin description** 

**Table 3. Pin description** 

|**Symbol**|**Pin**|**Description**|
|---|---|---|
|SDA|1|Digital I/O. I<sup>2</sup>C-bus serial bidirectional data line; open-drain.|
|SCL|2|Digital input. I<sup>2</sup>C-bus serial clock input.|
|OS|3|Overtemperature Shutdown output; open-drain.|
|GND|4|Ground. To be connected to the system ground.|
|A2|5|Digital input. User-defined address bit 2.|
|A1|6|Digital input. User-defined address bit 1.|
|A0|7|Digital input. User-defined address bit 0.|
|VCC|8|Power supply.|



## **7. Functional description** 

### **7.1 General operation** 

The LM75B uses the on-chip band gap sensor to measure the device temperature with the resolution of 0.125 C and stores the 11-bit two’s complement digital data, resulted from 11-bit A-to-D conversion, into the device Temp register. This Temp register can be read at any time by a controller on the I<sup>2</sup> C-bus. Reading temperature data does not affect the conversion in progress during the read operation. 

The device can be set to operate in either mode: normal or shutdown. In normal operation mode, the temp-to-digital conversion is executed every 100 ms and the Temp register is updated at the end of each conversion. During each ‘conversion period’ (Tconv) of about 100 ms the device takes only about 10 ms, called ‘temperature conversion time’ (tconv(T)), to complete a temperature-to-data conversion and then becomes idle for the time remaining in the period. This feature is implemented to significantly reduce the device power dissipation. In shutdown mode, the device becomes idle, data conversion is disabled and the Temp register holds the latest result; however, the device I<sup>2</sup> C-bus interface is still active and register write/read operation can be performed. The device operation mode is controllable by programming bit B0 of the configuration register. The temperature conversion is initiated when the device is powered-up or put back into normal mode from shutdown. 

In addition, at the end of each conversion in normal mode, the temperature data (or Temp) in the Temp register is automatically compared with the overtemperature shutdown threshold data (or Tth(ots)) stored in the Tos register, and the hysteresis data (or Thys) stored in the Thyst register, in order to set the state of the device OS output accordingly. The device Tos and Thyst registers are write/read capable, and both operate with 9-bit two’s complement digital data. To match with this 9-bit operation, the Temp register uses only the 9 MSB bits of its 11-bit data for the comparison. 

The way that the OS output responds to the comparison operation depends upon the OS operation mode selected by configuration bit B1, and the user-defined fault queue defined by configuration bits B3 and B4. 

All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 5 of 37** 

LM75B 

**Product data sheet**

<!-- page: 6 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

In OS comparator mode, the OS output behaves like a thermostat. It becomes active when the Temp exceeds the Tth(ots), and is reset when the Temp drops below the Thys. Reading the device registers or putting the device into shutdown does not change the state of the OS output. The OS output in this case can be used to control cooling fans or thermal switches. 

In OS interrupt mode, the OS output is used for thermal interruption. When the device is powered-up, the OS output is first activated only when the Temp exceeds the Tth(ots); then it remains active indefinitely until being reset by a read of any register. Once the OS output has been activated by crossing Tth(ots) and then reset, it can be activated again only when the Temp drops below the Thys; then again, it remains active indefinitely until being reset by a read of any register. The OS interrupt operation would be continued in this sequence: Tth(ots) trip, Reset, Thys trip, Reset, Tth(ots) trip, Reset, Thys trip, Reset, etc. Putting the device into the shutdown mode by setting the bit 0 of the configuration register also resets the OS output. 

In both cases, comparator mode and interrupt mode, the OS output is activated only if a number of consecutive faults, defined by the device fault queue, has been met. The fault queue is programmable and stored in the two bits, B3 and B4, of the Configuration register. Also, the OS output active state is selectable as HIGH or LOW by setting accordingly the configuration register bit B2. 

At power-up, the device is put into normal operation mode, the Tth(ots) is set to 80 C, the Thys is set to 75 C, the OS active state is selected LOW and the fault queue is equal to 1. The temp reading data is not available until the first conversion is completed in about 100 ms. 

The OS response to the temperature is illustrated in <u>Figure 6.</u> 



<!-- Start of picture text -->
Tth(ots)<br>Thys<br>reading temperature limits<br>OS reset<br>OS active<br>OS output in comparator mode<br>OS reset<br>(1) (1) (1)<br>OS active<br>OS output in interrupt mode<br>002aae334<br><!-- End of picture text -->

- (1) OS is reset by either reading register or putting the device in shutdown mode. It is assumed that the fault queue is met at each Tth(ots) and Thys crossing point. 

**Fig 6. OS response to temperature** 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**6 of 37**

<!-- page: 7 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

### **7.2 I**<sup>**2**</sup> **C-bus serial interface** 

The LM75B can be connected to a compatible 2-wire serial interface I<sup>2</sup> C-bus as a slave device under the control of a controller or master device, using two device terminals, SCL and SDA. The controller must provide the SCL clock signal and write/read data to/from the device through the SDA terminal. Notice that if the I<sup>2</sup> C-bus common pull-up resistors have not been installed as required for I<sup>2</sup> C-bus, then an external pull-up resistor, about 10 k, is needed for each of these two terminals. The bus communication protocols are described in <u>Section 7.10.</u> 

#### **7.2.1 Bus fault time-out** 

If the SDA line is held LOW for longer than tto (75 ms minimum / 13.3 Hz; guaranteed at 50 ms minimum / 20 Hz), the LM75B will reset to the idle state (SDA released) and wait for a new START condition. This ensures that the LM75B will never hang up the bus should there be conflict in the transmission sequence. 

### **7.3 Slave address** 

The LM75B slave address on the I<sup>2</sup> C-bus is partially defined by the logic applied to the device address pins A2, A1 and A0. Each of them is typically connected either to GND for logic 0, or to VCC for logic 1. These pins represent the three LSB bits of the device 7-bit address. The other four MSB bits of the address data are preset to ‘1001’ by hard wiring inside the LM75B. Table 4 shows the device’s complete address and indicates that up to 8 devices can be connected to the same bus without address conflict. Because the input pins, SCL, SDA and A2 to A0, are not internally biased, it is important that they should not be left floating in any application. 

**Table 4. Address table** _1 = HIGH; 0 = LOW._ 

|**MSB**||**LSB**|
|---|---|---|
|1<br>0<br>0<br>1<br>A2|A1|A0|



### **7.4 Register list** 

The LM75B contains four data registers beside the pointer register as listed in Table 5. The pointer value, read/write capability and default content at power-up of the registers are also shown in Table 5. 

**Table 5. Register table** 

|**Register**<br>**name**|**Pointer**<br>**value**|**R/W**|**POR**<br>**state**|**Description**|
|---|---|---|---|---|
|Conf|01h|R/W|00h|Configuration register: contains a single 8-bit data<br>byte; to set the device operating condition; default = 0.|
|Temp|00h|read only|n/a|Temperature register: contains two 8-bit data bytes;<br>to store the measured Temp data.|
|Tos|03h|R/W|5000h|Overtemperature shutdown threshold register:<br>contains two 8-bit data bytes; to store the<br>overtemperature shutdown Tth(ots)limit;<br>default = 80C.|
|Thyst|02h|R/W|4B00h|Hysteresis register: contains two 8-bit data bytes;<br>to store the hysteresis Thyslimit; default = 75C.|



© NXP B.V. 2015. All rights reserved. **7 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 8 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

#### **7.4.1 Pointer register** 

The Pointer register contains an 8-bit data byte, of which the two LSB bits represent the pointer value of the other four registers, and the other 6 MSB bits are equal to 0, as shown in <u>Table 6</u> and Table 7. The Pointer register is not accessible to the user, but is used to select the data register for write/read operation by including the pointer data byte in the bus command. 

**Table 6. Pointer register** 

|**B7**|**B6**|**B5**<br>**B4**<br>**B3**|**B2**|**B[1:0]**|
|---|---|---|---|---|
|0|0|0<br>0<br>0|0|pointer value|
|**Table 7.**|**Pointer**|**value**|||
|**B1**|**B0**|**Selected register**|||
|0|0|Temperature register (Temp)|||
|0|1|Configuration register (Conf)|||
|1|0|Hysteresis register (Thyst)|||
|1|1|Overtemperature shutdown register|(Tos)||



Because the Pointer value is latched into the Pointer register when the bus command (which includes the pointer byte) is executed, a read from the LM75B may or may not include the pointer byte in the statement. To read again a register that has been recently read and the pointer has been preset, the pointer byte does not have to be included. To read a register that is different from the one that has been recently read, the pointer byte must be included. However, a write to the LM75B must always include the pointer byte in the statement. The bus communication protocols are described in <u>Section 7.10.</u> 

At power-up, the Pointer value is equal to 00 and the Temp register is selected; users can then read the Temp data without specifying the pointer byte. However, the first temperature reading will be incorrect and must be ignored. Subsequent reads of the temperature register will be correct. 

#### **7.4.2 Configuration register** 

The Configuration register (Conf) is a write/read register and contains an 8-bit non-complement data byte that is used to configure the device for different operation conditions. Table 8 shows the bit assignments of this register. 

**Table 8. Conf register** _Legend: * = default value._ 

|**Bit**|**Symbol**|**Access**|**Value**|**Description**|
|---|---|---|---|---|
|B[7:5]|reserved|R/W|000*|reserved for manufacturer’s use; should be kept as<br>zeroes for normal operation|
|B[4:3]|OS_F_QUE[1:0]|R/W||OS fault queue programming|
||||00*|queue value = 1|
||||01|queue value = 2|
||||10|queue value = 4|
||||11|queue value = 6|



All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015 8 of 37**

<!-- page: 9 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

**Table 8. Conf register** _…continued Legend: * = default value._ 

|**Bit**|**Symbol**|**Access**|**Value**|**Description**|
|---|---|---|---|---|
|B2|OS_POL|R/W||OS polarity selection|
||||0*|OS active LOW|
||||1|OS active HIGH|
|B1|OS_COMP_INT|R/W||OS operation mode selection|
||||0*|OS comparator|
||||1|OS interrupt|
|B0|SHUTDOWN|R/W||device operation mode selection|
||||0*|normal|
||||1|shutdown|



#### **7.4.3 Temperature register** 

The Temperature register (Temp) holds the digital result of temperature measurement or monitor at the end of each analog-to-digital conversion. This register is read-only and contains two 8-bit data bytes consisting of one Most Significant Byte (MSByte) and one Least Significant Byte (LSByte). However, only 11 bits of those two bytes are used to store the Temp data in two’s complement format with the resolution of 0.125 C. <u>Table 9</u> shows the bit arrangement of the Temp data in the data bytes. 

**Table 9. Temp register** 

|**MSB**|**yte**|||||||**LSBy**|**te**|||||||
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|7|6|5|4|3|2|1|0|7|6|5|4|3|2|1|0|
|D10|D9|D8|D7|D6|D5|D4|D3|D2|D1|D0|X|X|X|X|X|



When reading register Temp, all 16 bits of the two data bytes (MSByte and LSByte) are provided to the bus and must be all collected by the controller to complete the bus operation. However, only the 11 most significant bits should be used, and the 5 least significant bits of the LSByte are zero and should be ignored. One of the ways to calculate the Temp value in C from the 11-bit Temp data is: 

1. If the Temp data MSByte bit D10 = 0, then the temperature is positive and Temp value (C) = +(Temp data)  0.125 C. 

2. If the Temp data MSByte bit D10 = 1, then the temperature is negative and Temp value (C) = (two’s complement of Temp data)  0.125 C. 

Examples of the Temp data and value are shown in Table 10. 

**Table 10. Temp register value** 

|**11-bit binary**<br>**(two’s complement)**|**Hexadecimal value**|**Decimal value**|**Value**|
|---|---|---|---|
|011 1111 1000|3F8|1016|+127.000C|
|011 1111 0111|3F7|1015|+126.875C|
|011 1111 0001|3F1|1009|+126.125C|
|011 1110 1000|3E8|1000|+125.000C|
|000 1100 1000|0C8|200|+25.000C|
|000 0000 0001|001|1|+0.125C|



© NXP B.V. 2015. All rights reserved. **9 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 10 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

**Table 10. Temp register value** _…continued_ 

|**11-bit binary**<br>|**Hexadecimal value**|**Decimal value**|**Value**|
|---|---|---|---|
|**(two’s complement)**||||
|000 0000 0000|000|0|0.000C|
|111 1111 1111|7FF|1|0.125C|
|111 0011 1000|738|200|25.000C|
|110 0100 1001|649|439|54.875C|
|110 0100 1000|648|440|55.000C|



For 9-bit Temp data application in replacing the industry standard LM75, just use only 9 MSB bits of the two bytes and disregard 7 LSB of the LSByte. The 9-bit Temp data with 0.5 C resolution of the LM75B is defined exactly in the same way as for the standard LM75 and it is here similar to the Tos and Thyst registers. 

The only MSByte of the temperature can also be read with the use of a one-byte reading command. Then the temperature resolution will be 1.00 C instead. 

#### **7.4.4 Overtemperature shutdown threshold (Tos) and hysteresis (Thyst) registers** 

These two registers, are write/read registers, and also called set-point registers. They are used to store the user-defined temperature limits, called overtemperature shutdown threshold (Tth(ots)) and hysteresis temperature (Thys), for the device watchdog operation. At the end of each conversion the Temp data will be compared with the data stored in these two registers in order to set the state of the device OS output; see <u>Section 7.1.</u> 

Each of the set-point registers contains two 8-bit data bytes consisting of one MSByte and one LSByte the same as register Temp. However, only 9 bits of the two bytes are used to store the set-point data in two’s complement format with the resolution of 0.5 C. <u>Table 11</u> and <u>Table 12</u> show the bit arrangement of the Tos data and Thyst data in the data bytes. 

Notice that because only 9-bit data are used in the set-point registers, the device uses only the 9 MSB of the Temp data for data comparison. 

**Table 11. Tos register** 

|**MSB**|**yte**|||||||**LSBy**|**te**|||||||
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|7|6|5|4|3|2|1|0|7|6|5|4|3|2|1|0|
|D8|D7|D6|D5|D4|D3|D2|D1|D0|X|X|X|X|X|X|X|



###### **Table 12. Thyst register** 

|**MSB**|**yte**|||||||**LSBy**|**te**|||||||
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|7|6|5|4|3|2|1|0|7|6|5|4|3|2|1|0|
|D8|D7|D6|D5|D4|D3|D2|D1|D0|X|X|X|X|X|X|X|



When a set-point register is read, all 16 bits are provided to the bus and must be collected by the controller to complete the bus operation. However, only the 9 most significant bits should be used and the 7 LSB of the LSByte are equal to zero and should be ignored. 

<u>Table 13</u> shows examples of the limit data and value. 

All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 10 of 37** 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 11 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

**Table 13. Tos and Thyst limit data and value** 

|**11-bit binary**<br>**(two’s complement)**|**Hexadecimal value**|**Decimal value**|**Value**|
|---|---|---|---|
|0 1111 1010|0FA|250|+125.0C|
|0 0011 0010|032|50|+25.0C|
|0 0000 0001|001|1|+0.5C|
|0 0000 0000|000|0|0.0C|
|1 1111 1111|1FF|1|0.5C|
|1 1100 1110|1CE|50|25.0C|
|1 1001 0010|192|110|55.0C|



### **7.5 OS output and polarity** 

The OS output is an open-drain output and its state represents results of the device watchdog operation as described in <u>Section 7.1. In order to observe this output state, an</u> external pull-up resistor is needed. The resistor should be as large as possible, up to 200 k, to minimize the Temp reading error due to internal heating by the high OS sinking current. 

The OS output active state can be selected as HIGH or LOW by programming bit B2 (OS_POL) of register Conf: setting bit OS_POL to logic 1 selects OS active HIGH and setting bit B2 to logic 0 sets OS active LOW. At power-up, bit OS_POL is equal to logic 0 and the OS active state is LOW. 

### **7.6 OS comparator and interrupt modes** 

As described in <u>Section 7.1, the device OS output responds to the result of the</u> comparison between register Temp data and the programmed limits, in registers Tos and Thyst, in different ways depending on the selected OS mode: OS comparator or OS interrupt. The OS mode is selected by programming bit B1 (OS_COMP_INT) of register Conf: setting bit OS_COMP_INT to logic 1 selects the OS interrupt mode, and setting to logic 0 selects the OS comparator mode. At power-up, bit OS_COMP_INT is equal to logic 0 and the OS comparator is selected. 

The main difference between the two modes is that in OS comparator mode, the OS output becomes active when Temp has exceeded Tth(ots) and reset when Temp has dropped below Thys, reading a register or putting the device into shutdown mode does not change the state of the OS output; while in OS interrupt mode, once it has been activated either by exceeding Tth(ots) or dropping below Thys, the OS output will remain active indefinitely until reading a register, then the OS output is reset. 

Temperature limits Tth(ots) and Thys must be selected so that Tth(ots) > Thys. Otherwise, the OS output state will be undefined. 

<u>provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers.</u> © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 11 of 37** 

All information provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers. 

LM75B 

**Product data sheet**

<!-- page: 12 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

### **7.7 OS fault queue** 

Fault queue is defined as the number of faults that must occur consecutively to activate the OS output. It is provided to avoid false tripping due to noise. Because faults are determined at the end of data conversions, fault queue is also defined as the number of consecutive conversions returning a temperature trip. The value of fault queue is selectable by programming the two bits B4 and B3 (OS_F_QUE[1:0]) in register Conf. Notice that the programmed data and the fault queue value are not the same. <u>Table 14</u> shows the one-to-one relationship between them. At power-up, fault queue data = 0 and fault queue value = 1. 

**Table 14. Fault queue table** 

|**Fault queue data**||**Fault queue value**|
|---|---|---|
|**OS_F_QUE[1]**|**OS_F_QUE[0]**|**Decimal**|
|0|0|1|
|0|1|2|
|1|0|4|
|1|1|6|



### **7.8 Shutdown mode** 

The device operation mode is selected by programming bit B0 (SHUTDOWN) of register Conf. Setting bit SHUTDOWN to logic 1 will put the device into shutdown mode. Resetting bit SHUTDOWN to logic 0 will return the device to normal mode. 

In shutdown mode, the device draws a small current of approximately 1.0 A and the power dissipation is minimized; the temperature conversion stops, but the I<sup>2</sup> C-bus interface remains active and register write/read operation can be performed. When the shutdown is set, the OS output will be unchanged in comparator mode and reset in interrupt mode. 

### **7.9 Power-up default and power-on reset** 

The LM75B always powers-up in its default state with: 

- Normal operation mode 

- OS comparator mode 

- Tth(ots) = 80 C 

- Thys = 75 C 

- OS output active state is LOW 

- Pointer value is logic 00 (Temp) 

When the power supply voltage is dropped below the device power-on reset level of approximately 1.0 V (POR) for over 2 s and then rises up again, the device will be reset to its default condition as listed above. 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**12 of 37**

<!-- page: 13 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

### **7.10 Protocols for writing and reading the registers** 

The communication between the host and the LM75B must strictly follow the rules as defined by the I<sup>2</sup> C-bus management. The protocols for LM75B register read/write operations are illustrated in <u>Figure 7</u> to <u>Figure 12 together with the following definitions:</u> 

1. Before a communication, the I<sup>2</sup> C-bus must be free or not busy. It means that the SCL and SDA lines must both be released by all devices on the bus, and they become HIGH by the bus pull-up resistors. 

2. The host must provide SCL clock pulses necessary for the communication. Data is transferred in a sequence of 9 SCL clock pulses for every 8-bit data byte followed by 1-bit status of the acknowledgement. 

3. During data transfer, except the START and STOP signals, the SDA signal must be stable while the SCL signal is HIGH. It means that the SDA signal can be changed only during the LOW duration of the SCL line. 

4. S: START signal, initiated by the host to start a communication, the SDA goes from HIGH to LOW while the SCL is HIGH. 

5. RS: RE-START signal, same as the START signal, to start a read command that follows a write command. 

6. P: STOP signal, generated by the host to stop a communication, the SDA goes from LOW to HIGH while the SCL is HIGH. The bus becomes free thereafter. 

7. W: write bit, when the write/read bit = LOW in a write command. 

8. R: read bit, when the write/read bit = HIGH in a read command. 

9. A: device acknowledge bit, returned by the LM75B. It is LOW if the device works properly and HIGH if not. The host must release the SDA line during this period in order to give the device the control on the SDA line. 

10. A’: master acknowledge bit, not returned by the device, but set by the master or host in reading 2-byte data. During this clock period, the host must set the SDA line to LOW in order to notify the device that the first byte has been read for the device to provide the second byte onto the bus. 

11. NA: Not Acknowledge bit. During this clock period, both the device and host release the SDA line at the end of a data transfer, the host is then enabled to generate the STOP signal. 

12. In a write protocol, data is sent from the host to the device and the host controls the SDA line, except during the clock period when the device sends the device acknowledgement signal to the bus. 

13. In a read protocol, data is sent to the bus by the device and the host must release the SDA line during the time that the device is providing data onto the bus and controlling the SDA line, except during the clock period when the master sends the master acknowledgement signal to the bus. 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**13 of 37**

<!-- page: 14 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL<br>SDA S 1 0 0 1 A2 A1 A0 W A 0 0 0 0 0 0 0 1 A 0 0 0 D4 D3 D2 D1 D0 A P<br>device address pointer byte configuration data byte<br>START write device device STOP<br>device acknowledge acknowledge<br>acknowledge 001aad624<br>Fig 7. Write configuration register (1-byte data)<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL (next)<br>SDA S 1 0 0 1 A2 A1 A0 W A 0 0 0 0 0 0 0 1 A RS (next)<br>device address pointer byte<br>START write device RE-START<br>device acknowledge<br>acknowledge<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL (cont.)<br>SDA (cont.) 1 0 0 1 A2 A1 A0 R A D7 D6 D5 D4 D3 D2 D1 D0 NA P<br>device address data byte from device<br>read master not STOP<br>device acknowledged<br>acknowledge 001aad625<br>Fig 8. Read configuration register including pointer byte (1-byte data)<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL<br>SDA S 1 0 0 1 A2 A1 A0 R A D7 D6 D5 D4 D3 D2 D1 D0 NA P<br>device address data byte from device<br>START read master not STOP<br>device acknowledged<br>acknowledge 001aad626<br>Fig 9. Read configuration or temp register with preset pointer (1-byte data)<br><!-- End of picture text -->

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**14 of 37**

<!-- page: 15 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL (next)<br>SDA S 1 0 0 1 A2 A1 A0 W A 0 0 0 0 0 0 P1 P0 A (next)<br>device address pointer byte<br>START write device<br>device acknowledge<br>acknowledge<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL (cont.)<br>SDA (cont.) D7 D6 D5 D4 D3 D2 D1 D0 A D7 D6 D5 D4 D3 D2 D1 D0 A P<br>MSByte data LSByte data<br>device STOP<br>device acknowledge<br>acknowledge 002aad036<br>Fig 10. Write Tos or Thyst register (2-byte data)<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9 0<br>SCL (next)<br>SDA S 1 0 0 1 A2 A1 A0 W A 0 0 0 0 0 0 P1 P0 A RS (next)<br>device address pointer byte<br>START write device RE-START<br>device acknowledge<br>acknowledge<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL (cont)<br>SDA (cont) 1 0 0 1 A2 A1 A0 R A D7 D6 D5 D4 D3 D2 D1 D0 A' D7 D6 D5 D4 D3 D2 D1 D0 NA P<br>device address MSByte from device LSByte from device<br>read master master not STOP<br>device acknowledge  acknowledged<br>acknowledge 002aad037<br>Fig 11. Read Temp, Tos or Thyst register including pointer byte (2-byte data)<br>1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9 1 2 3 4 5 6 7 8 9<br>SCL<br>SDA S 1 0 0 1 A2 A1 A0 R A D7 D6 D5 D4 D3 D2 D1 D0 A' D7 D6 D5 D4 D3 D2 D1 D0 NA P<br>device address MSByte from device LSByte from device<br>START read master master not STOP<br>device acknowledge acknowledged<br>acknowledge 002aad038<br>Fig 12. Read Temp, Tos or Thyst register with preset pointer (2-byte data)<br><!-- End of picture text -->

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**15 of 37**

<!-- page: 16 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **8. Application design-in information** 

### **8.1 Typical application** 



<!-- Start of picture text -->
power supply<br>0.1  μ F<br>BUS 10 k Ω 10 k Ω VCC 10 k Ω<br>PULL-UP<br>RESISTORS SCL 8<br>2<br>I 2 C-BUS SDA<br>1<br>OS DETECTOR OR<br>LM75B 3<br>A2 INTERRUPT LINE<br>5<br>A1<br>DIGITAL LOGIC 6<br>A0<br>7<br>4<br>GND<br>002aad457<br>Fig 13. Typical application<br><!-- End of picture text -->

### **8.2 LM75A and LM75B comparison** 

###### **Table 15. LM75A and LM75B comparison** 

|**Description**|**LM75A**|**LM75B**|
|---|---|---|
|availability of the XSON8U (3 mm2 mm) package type|no|yes|
|OS output auto-reset when SHUTDOWN bit is set in interrupt mod~~e~~<sup>[1]</sup>|no|yes|
|support single-byte reading of the Temp registers without bus lockup<sup>[2]</sup>|no|yes|
|bus fault time-out (75 ms, 200 ms)<sup>[3]</sup>|no|yes|
|minimum data hold time (tHD;DAT)<sup>[4]</sup>|10 ns|0 ns|
|ratio of conversion time / conversion period (typical)<sup>[5]</sup>|100 ms / 100 ms|10 ms / 100 ms|
|supply current in shutdown mode (typical value)|3.5A|0.2A|
|HBM ESD protection level (minimum)|>2000 V|>4500 V|
|MM ESD protection level (minimum)|>200 V|>450 V|
|CDM ESD protection level (minimum)|>1000 V|>2000 V|



- [1] This option is updated to be compatible with the competitive parts. When the OS output has been activated in the interrupt mode due to a temp limit violation, if the Configuration Shutdown bit B0 is set (to the LM75A), then the OS output activated status remains unchanged, while (to the LM75B) the OS will be reset. The latter is compatible with the operation condition of the competitive parts. 

- [2] The LM75 series is intentionally designed to provide two successive temperature data bytes (MSByte and LSByte) for the 11-bit data resolution and both bytes should be read in a typical application. In some specific applications, when only the MSByte is read using a single-byte read command, it often happens that if bit D7 of the LSByte is zero, then the device will hold the SDA bus in a LOW state forever, resulting in a bus hang-up problem, and the bus cannot be released until the device power is reset. This condition exists for the LM75A but not for the LM75B. For the LM75B the temperature can be read either one byte or two bytes without a hang-up problem. 

- [3] The bus time-out is included for releasing the LM75B device operation whenever the SDA input is kept at a LOW state for too long (longer than the LM75B time-out duration) due to a fault from the host. The trade-off for this option is the limitation of the I<sup>2</sup> C-bus low frequency operation to be limited to 20 Hz. This option is compatible with some of the latest versions of the competitive parts. 

- [4] The data hold time is improved to increase the timing margin in I<sup>2</sup> C-bus operation. 

All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 16 of 37** 

LM75B **Product data sheet**

<!-- page: 17 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

[5] The LM75B performs the temperature-to-data conversions with a much higher speed than the LM75A. While the LM75A takes almost the whole of conversion period (Tconv) time of about 100 ms to complete a conversion, the LM75B takes only about<sup>1</sup> ⁄10 of the period, or about 10 ms. Therefore, the conversion period (Tconv) is the same, but the temperature conversion time (tconv(T)) is different between the two parts. A shorter conversion time is applied to significantly reduce the device’s average power dissipation. During each conversion period, when the conversion is completed, the LM75B becomes idled and the power is reduced, resulting in a lesser average power consumption. 

### **8.3 Temperature accuracy** 

Because the local channel of the temperature sensor measures its own die temperature that is transferred from its body, the temperature of the device body must be stabilized and saturated for it to provide the stable readings. Because the LM75B operates at a low power level, the thermal gradient of the device package has a minor effect on the measurement. The accuracy of the measurement is more dependent upon the definition of the environment temperature, which is affected by different factors: the printed-circuit board on which the device is mounted; the air flow contacting the device body (if the ambient air temperature and the printed-circuit board temperature are much different, then the measurement may not be stable because of the different thermal paths between the die and the environment). The stabilized temperature liquid of a thermal bath will provide the best temperature environment when the device is completely dipped into it. A thermal probe with the device mounted inside a sealed-end metal tube located in consistent temperature air also provides a good method of temperature measurement. 

If you would like to calculate the effect of self-heating, use <u>Equation 1</u> below: 

<u>Equation 1 is the formula to calculate the effect of self-heating:</u> 

 _T_ = _Rth_  _j_ - _a_    _VDD_  _IDD_  _AV_  +  _VOL_  _SDA_   _IOL_  _sink_  _SDA_  +  _VOL_  _EVENT_   _IOL_  _sink_  _EVENT_  

(1) 

where: 

T = Tj  Tamb Tj = junction temperature Tamb = ambient temperature Rth(j-a) = package thermal resistance VDD = supply voltage 

IDD(AV) = average supply current 

VOL(SDA) = LOW-level output voltage on pin SDA 

VOL(EVENT) = LOW-level output voltage on pin EVENT IOL(sink)(SDA) = SDA output current LOW 

IOL(sink)EVENT = EVENT output current LOW 

##### **Calculation example:** 

Tamb (typical temperature inside the notebook) = 50 C IDD(AV) = 400 A VDD = 3.6 V Maximum VOL(SDA) = 0.4 V IOL(sink)(SDA) = 1 mA 

All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 17 of 37** 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 18 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

VOL(EVENT) = 0.4 V IOL(sink)EVENT = 3 mA Rth(j-a) = 56 C/W 

Self heating due to power dissipation is: 

 _T_ = _56_   _3.6_  _0.4_  +  _0.4_  _3_  +  _0.4_  _1_  = _56_  _C_  _W_  _3.04 mW_ = _0.17_  _C_ 

(2) 

### **8.4 Noise effect** 

The LM75B device design includes the implementation of basic features for a good noise immunity: 

- The low-pass filter on both the bus pins SCL and SDA; 

- The hysteresis of the threshold voltages to the bus input signals SCL and SDA, about 500 mV minimum; 

- All pins have ESD protection circuitry to prevent damage during electrical surges. The ESD protection on the address, OS, SCL and SDA pins it to ground. The latch-back based device breakdown voltage of address/OS is typically 11 V and SCL/SDA is typically 9.5 V at any supply voltage but will vary over process and temperature. Since there are no protection diodes from SCL or SDA to VCC, the LM75B will not hold the I<sup>2</sup> C lines LOW when VCC is not supplied and therefore allow continued I<sup>2</sup> C-bus operation if the LM75B is de-powered. 

However, good layout practices and extra noise filters are recommended when the device is used in a very noisy environment: 

- Use decoupling capacitors at VCC pin. 

- Keep the digital traces away from switching power supplies. 

- Apply proper terminations for the long board traces. 

- Add capacitors to the SCL and SDA lines to increase the low-pass filter characteristics. 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**18 of 37**

<!-- page: 19 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **9. Limiting values** 

**Table 16. Limiting values** _In accordance with the Absolute Maximum Rating System (IEC 60134)._ 

|**Symbol**|**Parameter**|**Conditions**|**Min**|**Max**|**Unit**|
|---|---|---|---|---|---|
|VCC|supply voltage||0.3|+6.0|V|
|VI|input voltage|at input pins|0.3|+6.0|V|
|II|input current|at input pins|5.0|+5.0|mA|
|IO(sink)|output sink current|on pin OS|-|10.0|mA|
|VO|output voltage|on pin OS|0.3|+6.0|V|
|Tstg|storage temperature||65|+150|C|
|Tj|junction temperature||-|150|C|



## **10. Recommended operating conditions** 

**Table 17. Recommended operating characteristics** 

|**Symbol**|**Parameter**<br>**Conditions**|**Min**|**Typ**|**Max**|**Unit**|
|---|---|---|---|---|---|
|VCC|supply voltage|2.8|-|5.5|V|
|Tamb|ambient temperature|55|-|+125|C|



© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**19 of 37**

<!-- page: 20 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **11. Static characteristics** 

**Table 18. Static characteristics** 

_VCC = 2.8 V to 5.5 V; Tamb =_  _55_  _C to +125_  _C; unless otherwise specified._ 

|**Symbol**|**Parameter**|**Conditions**|**Min**|**Ty****~~p~~**<sup>**[1]**</sup>|**Max**|**Unit**|
|---|---|---|---|---|---|---|
|Tacc|temperature accuracy|Tamb=25C to +100C|2|-|+2|C|
|||Tamb=55C to +125C|3|-|+3|C|
|Tres|temperature resolution|11-bit digital temp data|-|0.125|-|C|
|tconv(T)|temperature conversion<br>time|normal mode|-|10|-|ms|
|Tconv|conversion period|normal mode|-|100|-|ms|
|IDD(AV)|average supply current|normal mode: I<sup>2</sup>C-bus inactive|-|100|200|A|
|||normal mode: I<sup>2</sup>C-bus active;<br>fSCL= 400 kHz|-|-|300|A|
|||shutdown mode|-|0.2|1.0|A|
|VIH|HIGH-level input voltage|digital pins (SCL, SDA, A2 to A0)|0.7VCC|-|VCC+ 0.3|V|
|VIL|LOW-level input voltage|digital pins|0.3|-|0.3VCC|V|
|VI(hys)|hysteresis of input voltage|SCL and SDA pins|-|300|-|mV|
|||A2, A1, A0 pins|-|150|-|mV|
|IIH|HIGH-level input current|digital pins; VI= VCC|1.0|-|+1.0|A|
|IIL|LOW-level input current|digital pins; VI= 0 V|1.0|-|+1.0|A|
|VOL|LOW-level output voltage|SDA and OS pins; IOL= 3 mA|-|-|0.4|V|
|||IOL= 4 mA|-|-|0.8|V|
|ILO|output leakage current|SDA and OS pins; VOH= VCC|-|-|10|A|
|Nfault|number of faults|programmable; conversions in<br>overtemperature-shutdown fault<br>queue|1|-|6||
|Tth(ots)|overtemperature<br>shutdown threshold<br>temperature|default value|-|80|-|C|
|Thys|hysteresis temperature|default value|-|75|-|C|
|Ci|input capacitance|digital pins|-|20|-|pF|



[1] Typical values are at VCC = 3.3 V and Tamb = 25 C. 

© NXP B.V. 2015. All rights reserved. **20 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 21 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
002aae198<br>300<br>IDD(AV)<br>( μ A) VCC = 5.5 V<br>4.5 V<br>200<br>3.3 V<br>2.8 V<br>100<br>0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br><!-- End of picture text -->

**Fig 14. Average supply current versus temperature; I**<sup>**2**</sup> **C-bus inactive** 



<!-- Start of picture text -->
002aae200<br>0.5<br>IDD(sd)<br>( μ A)<br>0.4<br>VCC = 5.5 V<br>4.5 V<br>0.3 3.3 V<br>2.8 V<br>0.2<br>0.1<br>0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br>Fig 16. Shutdown mode supply current<br>versus temperature<br>002aae202<br>0.5<br>VOL(SDA)<br>(V)<br>0.4 V CC  = 5.5 V<br>4.5 V<br>3.3 V<br>0.3 2.8 V<br>0.2<br>0.1<br>0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br>Fig 18. LOW-level output voltage on pin SDA<br>versus temperature; IOL = 4 mA<br><!-- End of picture text -->



<!-- Start of picture text -->
002aae199<br>300<br>VCC = 5.5 V<br>IDD(AV) 4.5 V<br>( μ A) 3.3 V<br>2.8 V<br>200<br>100<br>0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br><!-- End of picture text -->

**Fig 15. Average supply current versus temperature; I**<sup>**2**</sup> **C-bus active** 



<!-- Start of picture text -->
002aae201<br>0.5<br>VOL(OS)<br>(V)<br>0.4<br>VCC = 5.5 V<br>0.3 4.5 V<br>3.3 V<br>2.8 V<br>0.2<br>0.1<br>0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br>Fig 17. LOW-level output voltage on pin OS<br>versus temperature; IOL = 4 mA<br>002aae203<br>2.0<br>Tacc<br>( ° C)<br>1.0<br>0<br>− 1.0<br>− 2.0<br>− 75 − 25 25 75 125<br>Tamb ( ° C)<br>Fig 19. Typical temperature accuracy versus<br>temperature; VCC = 3.3 V<br><!-- End of picture text -->

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**21 of 37**

<!-- page: 22 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **12. Dynamic characteristics** 

**Table 19. I**<sup>**2**</sup> **C-bus interface dynamic characteristics**<sup>**<u>[1]</u>**</sup> _VCC = 2.8 V to 5.5 V; Tamb =_  _55_  _C to +125_  _C; unless otherwise specified._ 

|**Symbol**|**Parameter**|**Conditions**||**Min**|**Typ**|**Max**|**Unit**|
|---|---|---|---|---|---|---|---|
|fSCL|SCL clock frequency|seeFigure 20||0.02|-|400|kHz|
|tHIGH|HIGH period of the SCL clock|||0.6|-|-|s|
|tLOW|LOW period of the SCL clock|||1.3|-|-|s|
|tHD;STA|hold time (repeated) START condition|||100|-|-|ns|
|tSU;DAT|data set-up time|||100|-|-|ns|
|tHD;DAT|data hold time|||0|-|-|ns|
|tSU;STO|set-up time for STOP condition|||100|-|-|ns|
|tf|fall time|SDA and OS outputs;<br>CL= 400 pF; IOL= 3 mA||-|250|-|ns|
|tto|time-out time||[2]<br>[3]|75|-|200|ms|



- [1] These specifications are guaranteed by design and not tested in production. 

- [2] This is the SDA time LOW for reset of serial interface. 

- [3] Holding the SDA line LOW for a time greater than tto will cause the LM75B to reset SDA to the idle state of the serial bus communication (SDA set HIGH). 



<!-- Start of picture text -->
0.7 × VDD<br>SDA<br>0.3 × VDD<br>tBUF<br>tf tLOW tSU;DAT tHD;STA tSP<br>tr tf tr<br>0.7 × VDD<br>SCL<br>0.3 × VDD<br>tHD;STA tHIGH tSU;STA tSU;ST O<br>S tHD;DAT Sr P S<br>002aab271<br><!-- End of picture text -->

**Fig 20. Timing diagram** 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**22 of 37**

<!-- page: 23 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **13. Package outline** 

###### **SO8: plastic small outline package; 8 leads; body width 3.9 mm** 

###### **SOT96-1** 



<!-- Start of picture text -->
D E A<br>X<br>c<br>y HE v M A<br>Z<br>8 5<br>Q<br>A2 A1 (A  )3 A<br>pin 1 index<br>θ<br>L p<br>1 4 L<br>e w M detail X<br>b p<br>0 2.5 5 mm<br>scale<br>DIMENSIONS (inch dimensions are derived from the original mm dimensions)<br>UNIT max.A A1 A2 A3 bp c D (1) E (2) e HE L Lp Q v w y Z (1) θ<br>0.25 1.45 0.49 0.25 5.0 4.0 6.2 1.0 0.7 0.7<br>mm 1.75 0.10 1.25 0.25 0.36 0.19 4.8 3.8 1.27 5.8 1.05 0.4 0.6 0.25 0.25 0.1 0.3 8o<br>0.010 0.057 0.019 0.0100 0.20 0.16 0.244 0.039 0.028 0.028 0o<br>inches 0.069 0.01 0.05 0.041 0.01 0.01 0.004<br>0.004 0.049 0.014 0.0075 0.19 0.15 0.228 0.016 0.024 0.012<br><!-- End of picture text -->



<!-- Start of picture text -->
Notes<br>1. Plastic or metal protrusions of 0.15 mm (0.006 inch) maximum per side are not included.<br>2. Plastic or metal protrusions of 0.25 mm (0.01 inch) maximum per side are not included.<br>OUTLINE  REFERENCES EUROPEAN<br>ISSUE DATE<br>VERSION  IEC  JEDEC  JEITA PROJECTION<br>99-12-27<br> SOT96-1 076E03  MS-012<br>03-02-18<br><!-- End of picture text -->

**Fig 21. Package outline SOT96-1 (SO8)** 

© NXP B.V. 2015. All rights reserved. **23 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 24 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

**TSSOP8: plastic thin shrink small outline package; 8 leads; body width 3 mm** 

###### **SOT505-1** 



<!-- Start of picture text -->
D E A<br>X<br>c<br>y HE v M A<br>Z<br>8 5<br>A2 A1 (A3) A<br>pin 1 index<br>θ<br>Lp<br>L<br>1 4<br>detail X<br>e bp w M<br>0 2.5 5 mm<br>scale<br>DIMENSIONS (mm are the original dimensions)<br>A<br>UNIT max. A1 A2 A3 bp c D (1) E (2) e HE L Lp v w y Z (1) θ<br>mm 1.1 0.15 0.95 0.25 0.45 0.28 3.1 3.1 0.65 5.1 0.94 0.7 0.1 0.1 0.1 0.70 6 °<br>0.05 0.80 0.25 0.15 2.9 2.9 4.7 0.4 0.35 0 °<br>Notes<br>1. Plastic or metal protrusions of 0.15 mm maximum per side are not included.<br>2. Plastic or metal protrusions of 0.25 mm maximum per side are not included.<br>OUTLINE  REFERENCES EUROPEAN<br>ISSUE DATE<br>VERSION  IEC  JEDEC  JEITA PROJECTION<br>99-04-09<br> SOT505-1<br>03-02-18<br><!-- End of picture text -->

**Fig 22. Package outline SOT505-1 (TSSOP8)** 

© NXP B.V. 2015. All rights reserved. **24 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 25 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

**XSON8: plastic extremely thin small outline package; no leads; 8 terminals; body 3 x 2 x 0.5 mm** 



<!-- Start of picture text -->
SOT996-2<br><!-- End of picture text -->



<!-- Start of picture text -->
D B A<br>E A A1<br>detail X<br>terminal 1<br>index area<br>e1<br>C<br>v C A B<br>L1 e b w C y1 C y<br>1 4<br>L2<br>L<br>8 5<br>X<br>0 1 2 mm<br>scale<br>Dimensions (mm are the original dimensions)<br>Unit (1) A A1 b D E e e1 L L1 L2 v w y y1<br>max 0.05 0.35 2.1 3.1 0.5 0.15 0.6<br>mm nom 0.5 0.5 1.5 0.1 0.05 0.05 0.1<br>min 0.00 0.15 1.9 2.9 0.3 0.05 0.4<br>sot996-2_po<br>Outline References European Issue date<br>version IEC JEDEC JEITA projection<br>07-12-21<br>SOT996-2<br>12-11-20<br><!-- End of picture text -->

**Fig 23. Package outline SOT996-2 (XSON8U)** 

<u>provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers.</u> © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 25 of 37** 

All information provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers. 

LM75B 

**Product data sheet**

<!-- page: 26 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

**HWSON8: plastic thermal enhanced very very thin small outline package; no leads; 8 terminals; body 2 x 3 x 0.75 mm** 



<!-- Start of picture text -->
SOT1069-2<br><!-- End of picture text -->



<!-- Start of picture text -->
X<br>D B A<br>A2<br>E A<br>A1<br>A3<br>terminal 1<br>detail X<br>index area<br>e1<br>C<br>terminal 1 v C A B<br>index area e b<br>w C y1 C y<br>1 4<br>L<br>K<br>E2<br>8 5<br>D2<br>0 1 2 mm<br>scale<br>Dimensions<br>Unit A (1) A1 A2 A3 b D (1) D2 E (1) E2 e e1 K L v w y y1<br>max 0.80 0.05 0.65 0.30 2.1 1.6 3.1 1.6 0.40 0.45<br>mm nom 0.75 0.02 0.55 0.2 0.25 2.0 1.5 3.0 1.5 0.5 1.5 0.35 0.40 0.1 0.05 0.05 0.05<br>min 0.70 0.00 0.45 0.18 1.9 1.4 2.9 1.4 0.30 0.35<br>Note<br>1. Plastic or metal protrusions of 0.075 mm maximum per side are not included. sot1069-2_po<br>Outline References European Issue date<br>version IEC JEDEC JEITA projection<br>09-11-18<br>SOT1069-2 - - - MO-229 - - -<br>12-04-18<br><!-- End of picture text -->

**Fig 24. Package outline SOT1069-2 (HWSON8)** 

<u>provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers.</u> © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 26 of 37** 

All information provided in this document is subject to legal disclaimers.rovided in this document is subject to legal disclaimers.ject to legal disclaimers.ect to legal disclaimers.gal disclaimers.al disclaimers. 

LM75B 

**Product data sheet**

<!-- page: 27 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **14. Soldering of SMD packages** 

This text provides a very brief insight into a complex technology. A more in-depth account of soldering ICs can be found in Application Note _AN10365 “Surface mount reflow soldering description”_ . 

### **14.1 Introduction to soldering** 

Soldering is one of the most common methods through which packages are attached to Printed Circuit Boards (PCBs), to form electrical circuits. The soldered joint provides both the mechanical and the electrical connection. There is no single soldering method that is ideal for all IC packages. Wave soldering is often preferred when through-hole and Surface Mount Devices (SMDs) are mixed on one printed wiring board; however, it is not suitable for fine pitch SMDs. Reflow soldering is ideal for the small pitches and high densities that come with increased miniaturization. 

### **14.2 Wave and reflow soldering** 

Wave soldering is a joining technology in which the joints are made by solder coming from a standing wave of liquid solder. The wave soldering process is suitable for the following: 

- Through-hole components 

- Leaded or leadless SMDs, which are glued to the surface of the printed circuit board 

Not all SMDs can be wave soldered. Packages with solder balls, and some leadless packages which have solder lands underneath the body, cannot be wave soldered. Also, leaded SMDs with leads having a pitch smaller than ~0.6 mm cannot be wave soldered, due to an increased probability of bridging. 

The reflow soldering process involves applying solder paste to a board, followed by component placement and exposure to a temperature profile. Leaded packages, packages with solder balls, and leadless packages are all reflow solderable. 

Key characteristics in both wave and reflow soldering are: 

- Board specifications, including the board finish, solder masks and vias 

- Package footprints, including solder thieves and orientation 

- The moisture sensitivity level of the packages 

- Package placement 

- Inspection and repair 

- Lead-free soldering versus SnPb soldering 

### **14.3 Wave soldering** 

Key characteristics in wave soldering are: 

- Process issues, such as application of adhesive and flux, clinching of leads, board transport, the solder wave parameters, and the time during which components are exposed to the wave 

- Solder bath specifications, including temperature and impurities 

All information provided in this document is subject to legal disclaimers. © NXP B.V. 2015. All rights reserved. **Rev. 6.1 — 6 February 2015 27 of 37** 

LM75B 

**Product data sheet**

<!-- page: 28 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

### **14.4 Reflow soldering** 

Key characteristics in reflow soldering are: 

- Lead-free versus SnPb soldering; note that a lead-free reflow process usually leads to higher minimum peak temperatures (see Figure 25) than a SnPb process, thus reducing the process window 

- Solder paste printing issues including smearing, release, and adjusting the process window for a mix of large and small components on one board 

- Reflow temperature profile; this profile includes preheat, reflow (in which the board is heated to the peak temperature) and cooling down. It is imperative that the peak temperature is high enough for the solder to make reliable solder joints (a solder paste characteristic). In addition, the peak temperature must be low enough that the packages and/or boards are not damaged. The peak temperature of the package depends on package thickness and volume and is classified in accordance with <u>Table 20</u> and 21 

**Table 20. SnPb eutectic process (from J-STD-020D)** 

|**Package thickness (mm)**|**Package reflow temperature (****C)**|
|---|---|
||**Volume (mm**<sup>**3**</sup>**)**|
||**< 350**<br>**350**|
|< 2.5|235<br>220|
|2.5|220<br>220|



**Table 21. Lead-free process (from J-STD-020D)** 

|**Package thickness (mm)**|**Package reflow te**|**mperature (****C)**||
|---|---|---|---|
||**Volume (mm**<sup>**3**</sup>**)**|||
||**< 350**|**350 to 2000**|**> 2000**|
|< 1.6|260|260|260|
|1.6 to 2.5|260|250|245|
|> 2.5|250|245|245|



Moisture sensitivity precautions, as indicated on the packing, must be respected at all times. 

Studies have shown that small packages reach higher temperatures during reflow soldering, see <u>Figure 25.</u> 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**28 of 37**

<!-- page: 29 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
maximum peak temperature<br>= MSL limit, damage level<br>temperature<br>minimum peak temperature<br>= minimum soldering temperature<br>peak<br> temperature<br>time<br>001aac844<br>MSL: Moisture Sensitivity Level<br>Fig 25. Temperature profiles for large and small components<br><!-- End of picture text -->

For further information on temperature profiles, refer to Application Note _AN10365 “Surface mount reflow soldering description”_ . 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**29 of 37**

<!-- page: 30 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **15. Soldering: PCB footprints** 



<!-- Start of picture text -->
5.50<br>0.60 (8 × )<br>1.30<br>4.00 6.60 7.00<br>1.27 (6 × )<br>solder lands<br>occupied area placement accuracy  ±  0.25 Dimensions in mm sot096-1_fr<br><!-- End of picture text -->

**Fig 26. PCB footprint for SOT96-1 (SO8); reflow soldering** 



<!-- Start of picture text -->
1.20 (2 × )<br>0.60 (6 × ) 0.3 (2 × ) enlarged solder land<br>1.30<br>4.00 6.60 7.00<br>1.27 (6 × )<br>5.50<br>board direction<br>solder lands solder resist<br>occupied area placement accurracy  ±  0.25 Dimensions in mm sot096-1_fw<br><!-- End of picture text -->

**Fig 27. PCB footprint for SOT96-1 (SO8); wave soldering** 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**30 of 37**

<!-- page: 31 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
3.600<br>2.950<br>0.725 0.125<br>0.125<br>5.750 3.600 3.200 5.500<br>1.150<br>0.600 0.450<br>0.650<br>solder lands occupied area Dimensions in mm sot505-1_fr<br><!-- End of picture text -->

**Fig 28. PCB footprint for SOT505-1 (TSSOP8); reflow soldering** 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**31 of 37**

<!-- page: 32 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
2.400 pa + oa<br>2.000<br>0.500 0.500<br>0.250 0.025<br>0.025<br>3.400<br>4.250 2.000 4.000<br>pa + oa<br>0.900<br>solder lands placement area Dimensions in mm<br>solder paste occupied area sot996-2_fr<br>Fig 29. PCB footprint for SOT996-2 (XSON8U); reflow soldering<br><!-- End of picture text -->

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**32 of 37**

<!-- page: 33 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 



<!-- Start of picture text -->
������������������������������������������������������������ ���������<br>��<br>� �<br>�<br>����<br>�� �� ���� ��� �� ��<br>����<br>����<br>���<br>�����������<br>��������������������<br>�����������������������������<br>�������������<br>����������������<br>� �� �� � � ��� ��� ��� ��� �� �� �� ���� ����<br>��� ���� ��� ����� ���� ��� ��� ��� ��� ���� ���� ��� � �<br>��������<br>���������� �������� ������������<br><!-- End of picture text -->

**Fig 30. PCB footprint for SOT1069-2 (HWSON8); reflow soldering** 

© NXP B.V. 2015. All rights reserved. **33 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 34 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

## **16. Abbreviations** 

**Table 22. Abbreviations** 

|**Acronym**|**Description**|
|---|---|
|A-to-D|Analog-to-Digital|
|CDM|Charged-Device Model|
|ESD|ElectroStatic Discharge|
|HBM|Human Body Model|
|I<sup>2</sup>C-bus|Inter-Integrated Circuit bus|
|I/O|Input/Output|
|LSB|Lease Significant Bit|
|LSByte|Least Significant Byte|
|MSB|Most Significant Bit|
|MSByte|Most Significant Byte|
|POR|Power-On Reset|



## **17. Revision history** 

**Table 23. Revision history** 

|**Document ID**|**Release date**|**Data sheet status**|**Change notice**<br>**Supersedes**|
|---|---|---|---|
|LM75B v.6.1|20150206|Product data sheet|-<br>LM75B v.6|
|Modifications:|**•** Section 7.4.<br>section. Furt|1“<br>Pointer register<br>”<br>:Added te<br>her explanation of actual ope|xt “However, the first temperature reading...” to end of<br>ration; no change to device.|
|LM75B v.6|20140811|Product data sheet|-<br>LM75B v.5|
|LM75B v.5|20140122|Product data sheet|-<br>LM75B v.4|
|LM75B v.4|20130207|Product data sheet|-<br>LM75B v.3|
|LM75B v.3|20111227|Product data sheet|-<br>LM75B v.2|
|LM75B v.2|20081209|Product data sheet|-<br>LM75B v.1|
|LM75B v.1|20081204|Product data sheet|-<br>-|



© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**34 of 37**

<!-- page: 35 -->

**LM75B** 

**NXP Semiconductors** 

**Digital temperature sensor and thermal watchdog** 

## **18. Legal information** 

### **18.1 Data sheet status** 

|**Document status**<sup>**[1]**</sup><br>**[2]**|**Product statu****~~s~~**<sup>**[3]**</sup>|**Definition**|
|---|---|---|
|Objective [short] data sheet|Development|This document contains data from the objective specification for product development.|
|Preliminary [short] data sheet|Qualification|This document contains data from the preliminary specification.|
|Product [short] data sheet|Production|This document contains the product specification.|



[1] Please consult the most recently issued document before initiating or completing a design. 

[2] The term ‘short data sheet’ is explained in section “Definitions”. 

[3] The product status of device(s) described in this document may have changed since this document was published and may differ in case of multiple devices. The latest product status [information is available on the Internet at URL http://www.nxp.com.](http://www.nxp.com) 

### **18.2 Definitions** 

**Draft —** The document is a draft version only. The content is still under internal review and subject to formal approval, which may result in modifications or additions. NXP Semiconductors does not give any representations or warranties as to the accuracy or completeness of information included herein and shall have no liability for the consequences of use of such information. 

**Short data sheet —** A short data sheet is an extract from a full data sheet with the same product type number(s) and title. A short data sheet is intended for quick reference only and should not be relied upon to contain detailed and full information. For detailed and full information see the relevant full data sheet, which is available on request via the local NXP Semiconductors sales office. In case of any inconsistency or conflict with the short data sheet, the full data sheet shall prevail. 

**Product specification —** The information and data provided in a Product data sheet shall define the specification of the product as agreed between NXP Semiconductors and its customer, unless NXP Semiconductors and customer have explicitly agreed otherwise in writing. In no event however, shall an agreement be valid in which the NXP Semiconductors product is deemed to offer functions and qualities beyond those described in the Product data sheet. 

### **18.3 Disclaimers** 

**Limited warranty and liability —** Information in this document is believed to be accurate and reliable. However, NXP Semiconductors does not give any representations or warranties, expressed or implied, as to the accuracy or completeness of such information and shall have no liability for the consequences of use of such information. NXP Semiconductors takes no responsibility for the content in this document if provided by an information source outside of NXP Semiconductors. 

In no event shall NXP Semiconductors be liable for any indirect, incidental, punitive, special or consequential damages (including - without limitation - lost profits, lost savings, business interruption, costs related to the removal or replacement of any products or rework charges) whether or not such damages are based on tort (including negligence), warranty, breach of contract or any other legal theory. 

Notwithstanding any damages that customer might incur for any reason whatsoever, NXP Semiconductors’ aggregate and cumulative liability towards customer for the products described herein shall be limited in accordance with the _Terms and conditions of commercial sale_ of NXP Semiconductors. 

**Right to make changes —** NXP Semiconductors reserves the right to make changes to information published in this document, including without limitation specifications and product descriptions, at any time and without notice. This document supersedes and replaces all information supplied prior to the publication hereof. 

**Suitability for use —** NXP Semiconductors products are not designed, authorized or warranted to be suitable for use in life support, life-critical or safety-critical systems or equipment, nor in applications where failure or malfunction of an NXP Semiconductors product can reasonably be expected to result in personal injury, death or severe property or environmental damage. NXP Semiconductors and its suppliers accept no liability for inclusion and/or use of NXP Semiconductors products in such equipment or applications and therefore such inclusion and/or use is at the customer’s own risk. 

**Applications —** Applications that are described herein for any of these products are for illustrative purposes only. NXP Semiconductors makes no representation or warranty that such applications will be suitable for the specified use without further testing or modification. 

Customers are responsible for the design and operation of their applications and products using NXP Semiconductors products, and NXP Semiconductors accepts no liability for any assistance with applications or customer product design. It is customer’s sole responsibility to determine whether the NXP Semiconductors product is suitable and fit for the customer’s applications and products planned, as well as for the planned application and use of customer’s third party customer(s). Customers should provide appropriate design and operating safeguards to minimize the risks associated with their applications and products. 

NXP Semiconductors does not accept any liability related to any default, damage, costs or problem which is based on any weakness or default in the customer’s applications or products, or the application or use by customer’s third party customer(s). Customer is responsible for doing all necessary testing for the customer’s applications and products using NXP Semiconductors products in order to avoid a default of the applications and the products or of the application or use by customer’s third party customer(s). NXP does not accept any liability in this respect. 

**Limiting values —** Stress above one or more limiting values (as defined in the Absolute Maximum Ratings System of IEC 60134) will cause permanent damage to the device. Limiting values are stress ratings only and (proper) operation of the device at these or any other conditions above those given in the Recommended operating conditions section (if present) or the Characteristics sections of this document is not warranted. Constant or repeated exposure to limiting values will permanently and irreversibly affect the quality and reliability of the device. 

**Terms and conditions of commercial sale —** NXP Semiconductors products are sold subject to the general terms and conditions of commercial [sale, as published at http://www.nxp.com/profile/terms, unless otherwise](http://www.nxp.com/profile/terms) agreed in a valid written individual agreement. In case an individual agreement is concluded only the terms and conditions of the respective agreement shall apply. NXP Semiconductors hereby expressly objects to applying the customer’s general terms and conditions with regard to the purchase of NXP Semiconductors products by customer. 

**No offer to sell or license —** Nothing in this document may be interpreted or construed as an offer to sell products that is open for acceptance or the grant, conveyance or implication of any license under any copyrights, patents or other industrial or intellectual property rights. 

© NXP B.V. 2015. All rights reserved. **35 of 37** 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015**

<!-- page: 36 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

**Export control —** This document as well as the item(s) described herein may be subject to export control regulations. Export might require a prior authorization from competent authorities. 

**Non-automotive qualified products —** Unless this data sheet expressly states that this specific NXP Semiconductors product is automotive qualified, the product is not suitable for automotive use. It is neither qualified nor tested in accordance with automotive testing or application requirements. NXP Semiconductors accepts no liability for inclusion and/or use of non-automotive qualified products in automotive equipment or applications. 

In the event that customer uses the product for design-in and use in automotive applications to automotive specifications and standards, customer (a) shall use the product without NXP Semiconductors’ warranty of the product for such automotive applications, use and specifications, and (b) whenever customer uses the product for automotive applications beyond NXP Semiconductors’ specifications such use shall be solely at customer’s 

own risk, and (c) customer fully indemnifies NXP Semiconductors for any liability, damages or failed product claims resulting from customer design and use of the product for automotive applications beyond NXP Semiconductors’ standard warranty and NXP Semiconductors’ product specifications. 

**Translations —** A non-English (translated) version of a document is for reference only. The English version shall prevail in case of any discrepancy between the translated and English versions. 

### **18.4 Trademarks** 

Notice: All referenced brands, product names, service names and trademarks are the property of their respective owners. **I**<sup>**2**</sup> **C-bus  —** logo is a trademark of NXP Semiconductors N.V. 

## **19. Contact information** 

For more information, please visit: **<u>http://www.nxp.com</u>** 

For sales office addresses, please send an email to: **<u>salesaddresses@nxp.com</u>** 

© NXP B.V. 2015. All rights reserved. 

All information provided in this document is subject to legal disclaimers. 

LM75B 

**Product data sheet** 

**Rev. 6.1 — 6 February 2015** 

**36 of 37**

<!-- page: 37 -->

**LM75B** 

**NXP Semiconductors** 

##### **Digital temperature sensor and thermal watchdog** 

## **20. Contents** 

|**1**|**General description . . . . . . . . . . . . . . . . . . . . . .  1**|**18**|**Legal information . . . . . . . . . . . . . . . . . . . . . .  35**|
|---|---|---|---|
|**2**|**Features and benefits . . . . . . . . . . . . . . . . . . . .  1**|18.1|Data sheet status . . . . . . . . . . . . . . . . . . . . . .  35|
|**3**|**Applications . . . . . . . . . . . . . . . . . . . . . . . . . . . .  2**|18.2<br>|Definitions . . . . . . . . . . . . . . . . . . . . . . . . . . .  35<br>|
|||18.3|Disclaimers . . . . . . . . . . . . . . . . . . . . . . . . . .  35|
|**4**<br>|**Ordering information. . . . . . . . . . . . . . . . . . . . .  3**<br>|18.4|Trademarks . . . . . . . . . . . . . . . . . . . . . . . . . .  36|
|4.1|Ordering options . . . . . . . . . . . . . . . . . . . . . . . .  3|||
|**5**|**Block diagram . . . . . . . . . . . . . . . . . . . . . . . . . .  4**|**19**<br>|**Contact information . . . . . . . . . . . . . . . . . . . .  36**<br>|
|**6**|<br>**Pinning information. . . . . . . . . . . . . . . . . . . . . .  4**|**20**|**Contents. . . . . . . . . . . . . . . . . . . . . . . . . . . . . .  37**|
|6.1|Pinning . . . . . . . . . . . . . . . . . . . . . . . . . . . . . . .  4|||
|6.2|Pin description . . . . . . . . . . . . . . . . . . . . . . . . .  5|||
|**7**|**Functional description . . . . . . . . . . . . . . . . . . .  5**|||
|7.1|General operation. . . . . . . . . . . . . . . . . . . . . . .  5|||
|7.2|<br>I<sup>2</sup>C-bus serial interface . . . . . . . . . . . . . . . . . . .  7|||
|7.2.1|Bus fault time-out . . . . . . . . . . . . . . . . . . . . . . .  7|||
|7.3|Slave address. . . . . . . . . . . . . . . . . . . . . . . . . .  7|||
|7.4|Register list. . . . . . . . . . . . . . . . . . . . . . . . . . . .  7|||
|7.4.1|Pointer register . . . . . . . . . . . . . . . . . . . . . . . . .  8|||
|7.4.2|Configuration register . . . . . . . . . . . . . . . . . . . .  8|||
|7.4.3|Temperature register . . . . . . . . . . . . . . . . . . . .  9|||
|7.4.4|Overtemperature shutdown threshold<br>(Tos) and hysteresis (Thyst) registers. . . . . . .  10|||
|7.5|OS output and polarity . . . . . . . . . . . . . . . . . .  11|||
|7.6|OS comparator and interrupt modes . . . . . . .  11|||
|7.7|<br>OS fault queue . . . . . . . . . . . . . . . . . . . . . . . .  12|||
|7.8|Shutdown mode . . . . . . . . . . . . . . . . . . . . . . .  12|||
|7.9|Power-up default and power-on reset . . . . . .  12|||
|7.10|Protocols for writing and reading the registers 13|||
|**8**|**Application design-in information . . . . . . . . .  16**|||
|8.1|Typical application . . . . . . . . . . . . . . . . . . . . .  16|||
|8.2|LM75A and LM75B comparison . . . . . . . . . . .  16|||
|8.3|Temperature accuracy . . . . . . . . . . . . . . . . . .  17|||
|8.4|Noise effect. . . . . . . . . . . . . . . . . . . . . . . . . . .  18|||
|**9**|**Limiting values. . . . . . . . . . . . . . . . . . . . . . . . .  19**|||
|**10**|**Recommended operating conditions. . . . . . .  19**|||
|**11**|**Static characteristics. . . . . . . . . . . . . . . . . . . .  20**|||
|**12**|**Dynamic characteristics . . . . . . . . . . . . . . . . .  22**|||
|**13**|**Package outline . . . . . . . . . . . . . . . . . . . . . . . .  23**|||
|**14**|**Soldering of SMD packages . . . . . . . . . . . . . .  27**|||
|14.1|Introduction to soldering . . . . . . . . . . . . . . . . .  27|||
|14.2|Wave and reflow soldering . . . . . . . . . . . . . . .  27|||
|14.3|<br>Wave soldering. . . . . . . . . . . . . . . . . . . . . . . .  27|||
|14.4|Reflow soldering . . . . . . . . . . . . . . . . . . . . . . .  28|||
|**15**|**Soldering: PCB footprints. . . . . . . . . . . . . . . .  30**|||
|**16**|**Abbreviations. . . . . . . . . . . . . . . . . . . . . . . . . .  34**|||
|**17**|**Revision history. . . . . . . . . . . . . . . . . . . . . . . .  34**|||



Please be aware that important notices concerning this document and the product(s) described herein, have been included in section ‘Legal information’. 

###### **© NXP B.V. 2015.** 

**All rights reserved.** 

For more information, please visit: http://www.nxp.com 

For sales office addresses, please send an email to: salesaddresses@nxp.com 

**Date of release: 6 February 2015 Document identifier: LM75B**
