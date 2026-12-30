#property copyright "Copyright 2026, Dr.Kittimasak Naijit"
#property link      "https://github.com/knares-mt5"
#property strict

#include "Types.mqh"
#include "Config.mqh"
#include "Logger.mqh"

//+------------------------------------------------------------------+
//| Ensemble Scorer - ระบบให้คะแนนถ่วงน้ำหนักและตัดสินใจขั้นสุดท้าย         |
//| ทำหน้าที่รวบรวมสัญญาณจากหลาย Engine และถ่วงน้ำหนักด้วยคะแนนของกฎ    |
//+------------------------------------------------------------------+

/**
 * RuleConfidence: ค่าความมั่นใจของสัญญาณ มาจากคะแนนของกฎ (rule-based) เท่านั้น ไม่ใช่ ML
 * เดิมจุดนี้เรียก NeuralBridge / KNARES_Model.onnx ซึ่งปิดถาวรในโค้ดและไม่เคยฝึก จึงถอดออก
 * ค่าที่คืนเท่ากับเส้นทางเดิมเมื่อ AI ปิด โมเดล ML ตัวเดียวของระบบอยู่ที่ MetaModel.mqh
 */
double RuleConfidence(const SignalPack &signal)
{
   // (ค่ากลาง 0.5 ต่ำกว่า MinEntryConfidence ทำให้ไม่มีสัญญาณไหนผ่านเลย)
   if(UseRuleScoreWhenAIOff)
      return MathMax(0.0, MathMin(1.0, signal.score));
   return 0.5;
}

/**
 * ResolveSignals: ฟังก์ชันตัดสินใจเลือกสัญญาณที่ดีที่สุด (Decision Making Engine)
 * อธิบายกระบวนการ:
 * 1. ระบบ Double Engine Bonus:
 *    - ตรวจสอบว่ามีสัญญาณจาก TrendEngine และ BreakoutEngine ไปในทิศทางเดียวกันหรือไม่
 *    - ถ้าใช่ จะบวกคะแนนพิเศษ (Bonus) เพื่อเพิ่มน้ำหนักให้สัญญาณนั้น
 * 2. การคำนวณน้ำหนัก (Weighting Process):
 *    - วนลูปทุกสัญญาณที่ได้รับมา
 *    - เรียกใช้ RuleConfidence เพื่อหาค่าความมั่นใจจากคะแนนของกฎ (Confidence)
 *    - กรองสัญญาณตามสภาวะตลาด (Smart Filtering) เช่น Volume ต่ำ หรือ ATR ต่ำผิดปกติ
 *    - คำนวณน้ำหนักรวม: Weight = Score * Confidence โดยทั้งคู่มาจากคะแนนของกฎ (เท่ากับ Score ยกกำลังสอง)
 * 3. การจัดการความขัดแย้ง (Conflict Resolution):
 *    - หากมีสัญญาณทั้ง Buy และ Sell พร้อมกัน จะต้องเปรียบเทียบน้ำหนัก
 *    - เลือกฝั่งที่ชนะขาดลอย (Dominant Majority) โดยใช้อัตราส่วน 1.5 เท่าขึ้นไป
 *    - หากก้ำกึ่งกัน (Conflicting) จะยกเลิกการเทรดเพื่อความปลอดภัย
 * 4. การตัดสินใจขั้นสุดท้าย (Final Selection):
 *    - ตรวจสอบน้ำหนักสุทธิว่าถึงเกณฑ์ (Threshold 0.42) หรือไม่
 *    - คืนค่าทิศทาง (BUY/SELL) และบันทึกข้อมูลสัญญาณลงใน final_signal
 */
ENUM_SIGNAL_DIRECTION ResolveSignals(SignalPack &signals[], const MarketSnapshot &features, SignalPack &final_signal)
{
   int signal_count = ArraySize(signals);
   if(signal_count == 0) return SIGNAL_NONE;

   double buy_weight = 0;
   double sell_weight = 0;
   
   // --- ขั้นตอนที่ 1: ตรวจสอบการยืนยันร่วมกัน (Double Engine Confirmation) ---
   bool trend_buy = false, trend_sell = false;
   bool breakout_buy = false, breakout_sell = false;
   for(int i=0; i<signal_count; i++)
   {
      if(signals[i].engine_name == "TrendEngine")
      {
         if(signals[i].direction == SIGNAL_BUY) trend_buy = true;
         if(signals[i].direction == SIGNAL_SELL) trend_sell = true;
      }
      if(signals[i].engine_name == "BreakoutEngine")
      {
         if(signals[i].direction == SIGNAL_BUY) breakout_buy = true;
         if(signals[i].direction == SIGNAL_SELL) breakout_sell = true;
      }
   }
   // หากมองตรงกันทั้งสองระบบ ให้เพิ่มคะแนนพิเศษเพื่อความแม่นยำ
   if((trend_buy && breakout_buy) || (trend_sell && breakout_sell))
   {
      for(int i=0; i<signal_count; i++)
      {
         if(signals[i].engine_name == "TrendEngine" || signals[i].engine_name == "BreakoutEngine")
         {
            signals[i].score += DoubleEngineBonusScore;
         }
      }
   }

   // --- ขั้นตอนที่ 2: วิเคราะห์คุณภาพและคำนวณน้ำหนักจากคะแนนของกฎ ---
   for(int i=0; i<signal_count; i++)
   {
      // ค่าความมั่นใจจากคะแนนของกฎ (ไม่ใช่ ML)
      double confidence = RuleConfidence(signals[i]);
      if(!MathIsValidNumber(confidence))
      {
         LogWarning("Rule confidence invalid. Fallback to 0.");
         confidence = 0.0;
      }
      confidence = MathMax(0.0, MathMin(1.0, confidence));
      signals[i].confidence = confidence;
      
      // เก็บค่าความมั่นใจล่าสุดไว้แสดงบน Dashboard
      if(signals[i].symbol == _Symbol) last_ai_confidence = confidence;

      double score = signals[i].score;
      
      // กรองสัญญาณตามปริมาณการซื้อขาย (Volume Filter)
      long prev_vol = iTickVolume(features.symbol, MainTF, 1);
      if(EnableVolumeFilter && (double)prev_vol < features.vol_median * (MinVolumePercentile / 100.0))
      {
         LogInfo(StringFormat("SmartFilter Blocked [%s]: Volume too low", signals[i].engine_name));
         signals[i].direction = SIGNAL_NONE; continue;
      }

      // กรองสัญญาณตามความผันผวน (Volatility Filter)
      if(EnableVolatilityFilter && features.atr < features.atr_median * MinAtrMultiplier)
      {
         LogInfo(StringFormat("SmartFilter Blocked [%s]: Volatility extremely low", signals[i].engine_name));
         signals[i].direction = SIGNAL_NONE; continue;
      }

      // คำนวณน้ำหนักสุทธิ: คะแนนกลยุทธ์ x ความมั่นใจจากกฎ
      double weight = score * confidence; 
      
      if(signals[i].direction == SIGNAL_BUY)  buy_weight += weight;
      if(signals[i].direction == SIGNAL_SELL) sell_weight += weight;
   }

   // --- ขั้นตอนที่ 3: จัดการกรณีสัญญาณขัดแย้งกัน (Conflict Resolution) ---
   if(buy_weight > 0 && sell_weight > 0)
   {
      double ratio = (buy_weight > sell_weight) ? (buy_weight / sell_weight) : (sell_weight / buy_weight);
      // ถ้าฝ่ายหนึ่งมีน้ำหนักมากกว่า 1.5 เท่า และมีคะแนนสูงพอ ให้เลือกฝ่ายที่ชนะ
      if(ratio >= 1.5 && (buy_weight >= 0.42 || sell_weight >= 0.42)) 
      {
         bool winner_ok = (buy_weight > sell_weight) ? (buy_weight >= 0.82) : (sell_weight >= 0.82);
         if(winner_ok)
         {
            LogInfo(StringFormat("Conflict Resolved: Active Majority selected (Ratio: %.2f)", ratio));
            if(buy_weight > sell_weight) sell_weight = 0; else buy_weight = 0;
         }
      }
      
      // หากน้ำหนักก้ำกึ่งกัน ให้ยกเลิกการเทรดเพื่อลดความเสี่ยง
      if(buy_weight > 0 && sell_weight > 0)
      {
         LogWarning(StringFormat("Weight Conflict Unresolved: Buy=%.2f Sell=%.2f Ratio=%.2f. Blocking entry.", buy_weight, sell_weight, ratio));
         return SIGNAL_NONE;
      }
   }

   // --- ขั้นตอนที่ 4: สรุปผลการตัดสินใจ ---
   double threshold = 0.42; // เกณฑ์น้ำหนักรวมขั้นต่ำในการเปิดออเดอร์
   
   if(buy_weight >= threshold)
   {
      // เลือกโครงสร้างสัญญาณฝั่ง Buy ที่มีคะแนนสูงสุดมาใช้งาน
      for(int i=0; i<signal_count; i++)
      {
         if(signals[i].direction == SIGNAL_BUY) { final_signal = signals[i]; break; }
      }
      return SIGNAL_BUY;
   }
   
   if(sell_weight >= threshold)
   {
      // เลือกโครงสร้างสัญญาณฝั่ง Sell ที่มีคะแนนสูงสุดมาใช้งาน
      for(int i=0; i<signal_count; i++)
      {
         if(signals[i].direction == SIGNAL_SELL) { final_signal = signals[i]; break; }
      }
      return SIGNAL_SELL;
   }

   return SIGNAL_NONE; // ไม่มีสัญญาณใดผ่านเกณฑ์
}
