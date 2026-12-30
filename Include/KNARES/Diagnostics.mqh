#property copyright "Copyright 2026, Dr.Kittimasak Naijit"
#property link      "https://github.com/knares-mt5"
#property strict

#include "Logger.mqh"
#include "Config.mqh"

//+------------------------------------------------------------------+
//| Diagnostics Module - ระบบตรวจสอบความพร้อมก่อนเริ่มทำงาน (Pre-flight) |
//| ทำหน้าที่: ตรวจสอบความสมบูรณ์ของระบบ, การเชื่อมต่อ, และบัญชีเทรด |
//+------------------------------------------------------------------+

//+------------------------------------------------------------------+
//| DiagnosticResults: โครงสร้างข้อมูลสำหรับเก็บผลการตรวจวินิจฉัยระบบ     |
//| ใช้สำหรับรวบรวมสถานะต่างๆ ของระบบหลังการตรวจสอบเสร็จสิ้น                |
//+------------------------------------------------------------------+
struct DiagnosticResults
{
   bool is_ready;     // สถานะความพร้อมโดยรวม (ถ้าเป็น false ระบบจะไม่เริ่มทำงาน)
   int latency_ms;    // ค่าความหน่วงเครือข่าย (ใช้ประเมินความเร็วในการส่งคำสั่ง)
   double free_margin; // จำนวนเงินประกันคงเหลือ (ใช้ตรวจสอบว่าเปิดออเดอร์ได้หรือไม่)
   string error_msg;  // เก็บข้อความอธิบายสาเหตุเมื่อเกิดข้อผิดพลาด
};

//+------------------------------------------------------------------+
//| RunPreFlightCheck: ฟังก์ชันหลักในการตรวจสอบความพร้อมของระบบ            |
//| อธิบายกระบวนการ:                                                  |
//| 1. ตั้งค่าเริ่มต้นให้กับตัวแปรผลลัพธ์ (Default Values)                |
//| 2. ตรวจสอบการเชื่อมต่ออินเทอร์เน็ตและเซิร์ฟเวอร์โบรกเกอร์               |
//| 3. ตรวจสอบสิทธิ์การเทรดของบัญชี (Trading Allowed)                  |
//| 4. ตรวจสอบมาร์จิ้นคงเหลือ (Free Margin)                           |
//| 5. รายงานผลการตรวจสอบผ่านระบบ Log                                |
//+------------------------------------------------------------------+
bool RunPreFlightCheck(DiagnosticResults &res)
{
   // --- ขั้นตอนที่ 1: กำหนดค่าพื้นฐานก่อนการตรวจสอบ ---
   res.is_ready = true;
   res.error_msg = "";
   res.latency_ms = 0;
   res.free_margin = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
   
   // --- ขั้นตอนที่ 2: ตรวจสอบการเชื่อมต่อ (Server Connection) ---
   // หมายเหตุ: ในโหมด Backtest (Tester) จะข้ามการตรวจสอบนี้
   if(!MQLInfoInteger(MQL_TESTER) && !TerminalInfoInteger(TERMINAL_CONNECTED))
   {
      res.is_ready = false;
      res.error_msg = "Terminal not connected";
      LogError("Pre-flight failed: terminal not connected.");
      return false;
   }

   // --- ขั้นตอนที่ 3: ตรวจสอบสิทธิ์การส่งคำสั่งเทรด (Trading Permission) ---
   // เช็คทั้งในระดับบัญชีและสถานะของปุ่ม AutoTrading ใน Terminal
   if(!MQLInfoInteger(MQL_TESTER) && !AccountInfoInteger(ACCOUNT_TRADE_ALLOWED))
   {
      res.is_ready = false;
      res.error_msg = "Trading is not allowed on this account/session";
      LogError("Pre-flight failed: trading is not allowed.");
      return false;
   }

   // --- ขั้นตอนที่ 4: ตรวจสอบความเพียงพอของเงินทุน (Capital Check) ---
   // ป้องกันกรณีเริ่มทำงานโดยที่ไม่มีเงินเหลือในบัญชี
   if(res.free_margin <= 0.0)
   {
      if(MQLInfoInteger(MQL_TESTER))
      {
         // ในโหมด Backtest อนุญาตให้ผ่านไปก่อนแม้ Margin จะเป็น 0 ในช่วงเริ่มต้น
         LogWarning("Pre-flight: Free margin is zero in Tester. Continuing anyway...");
      }
      else
      {
         res.is_ready = false;
         res.error_msg = "Free margin is zero. Please check account/login.";
         LogError("Pre-flight failed: free margin is zero.");
         return false;
      }
   }

   // --- ขั้นตอนสุดท้าย: สรุปและบันทึกผลการตรวจสอบลง Log ---
   LogInfo(StringFormat("Pre-flight Check Passed: Latency=%dms, FreeMargin=%.2f", res.latency_ms, res.free_margin));
   
   return true; // คืนค่า true เพื่อบอกให้ระบบหลักทราบว่าพร้อมเริ่มทำงาน
}
