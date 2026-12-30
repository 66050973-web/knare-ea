#property copyright "Copyright 2026, Dr.Kittimasak Naijit"
#property link      "https://github.com/knares-mt5"
#property strict

#include "Config.mqh"
#include "Types.mqh"
#include "SharedGlobals.mqh"
#include "Logger.mqh"
#include "MarketData.mqh"
#include "StatArbEngine.mqh"
#include "RiskEngine.mqh"
#include "ExecutionEngine.mqh"
#include "TradeTracking.mqh"
#include "ReasonLogger.mqh"

//+------------------------------------------------------------------+
//| Apex Analytics Module - ระบบวิเคราะห์คู่เงินสัมพันธ์และพยากรณ์ขั้นสูง      |
//| ทำหน้าที่: จัดการลอจิกการเทรดแบบคู่ (Arbitrage) และประเมินความเสี่ยงเชิงสถิติ |
//+------------------------------------------------------------------+

/**
 * RunStatArbApexCycle: วิเคราะห์และเทรดแบบคู่ (Statistical Arbitrage)
 * ทำหน้าที่ประเมินความสัมพันธ์ระหว่าง 2 คู่เงิน (เช่น EURUSD และ GBPUSD) 
 * หากราคาเบี่ยงเบนจากค่าสถิติที่ควรจะเป็น ระบบจะทำการเปิดออเดอร์สวนทางกัน (Hedge)
 * 
 * @param symbol สัญลักษณ์ปัจจุบัน
 * @param is_new_bar ตรวจสอบว่าเป็นแท่งเทียนใหม่หรือไม่
 * @param snapshot ข้อมูลตลาดปัจจุบัน
 */
void RunStatArbApexCycle(const string symbol, bool is_new_bar, const MarketSnapshot &snapshot)
{
   // จำกัดให้ประเมินเฉพาะตอนเกิดแท่งใหม่ของ symbol หลัก (ในตัวอย่างคือ EURUSD) เพื่อลดภาระการประมวลผล
   if(!TradeOnlyChartSymbol && is_new_bar && symbol == "EURUSD")
   {
      PairSnapshot p_snap;
      SignalPack sig_a, sig_b;
      
      // 1. สร้างสัญญาณเทรดแบบคู่ (Pair Trading) โดยคำนวณ Z-Score และ Beta ของความสัมพันธ์
      if(BuildPairSignal("EURUSD", G_STATARB_PAIR_B, p_snap, sig_a, sig_b))
      {
         RiskDecision r_a, r_b;
         
         // 2. ประเมินความเสี่ยงสำหรับคู่เงินแรก (Symbol A)
         if(EvaluateRisk(sig_a, snapshot, r_a))
         {
            // 3. กำหนดรายละเอียดสำหรับคู่เงินที่สอง (Symbol B) เพื่อทำการ Hedge
            sig_b.entry_price = SymbolInfoDouble(sig_b.symbol, SYMBOL_BID);
            r_b.allowed = true;
            
            // คำนวณขนาดลอตของคู่ที่สองให้สัมพันธ์กับคู่แรกตามค่า Beta (Ratio)
            r_b.lots = NormalizeLot(sig_b.symbol, r_a.lots * p_snap.ratio); 
            
            // 4. หากขนาดลอตถูกต้อง ให้ส่งคำสั่งเข้าตลาดพร้อมกันทั้งสองคู่เงิน
            if(r_b.lots > 0)
            {
               LogInfo(StringFormat("StatArb Apex: Z-Score %.2f, Beta %.2f. Executing Dynamic Hedge.", p_snap.ratio_zscore, p_snap.ratio));
               SendOrderWithRetry(sig_a, r_a); // เปิดออเดอร์ไม้แรก
               SendOrderWithRetry(sig_b, r_b); // เปิดออเดอร์ไม้ที่สอง (Hedge)
               UpdateEntryCooldown(symbol);    // เข้าสู่โหมดพักการเทรดชั่วคราว
            }
         }
      }
   }
}
