#property copyright "Copyright 2026, Dr.Kittimasak Naijit"
#property link      "https://github.com/knares-mt5"
#property strict

#include "Types.mqh"
#include "Config.mqh"
#include "Logger.mqh"
#include "MarketData.mqh"
#include "FeatureEngine.mqh"

//+------------------------------------------------------------------+
//| Meta-label Model - โมเดล ML ตัวเดียวของระบบ (Logistic Regression, ONNX)   |
//| MLMode: Off = ไม่โหลดและไม่คำนวณ, Gate = กรองไม้, Size = ปรับขนาดลอต       |
//| ผลประเมิน: docs/ML_EVALUATION_TH.md (ยังไม่มีหลักฐานว่าช่วย จึงปิดเป็นค่าเริ่มต้น) |
//| โมเดลทำนาย "ความน่าจะเป็นที่ไม้นี้จะจบด้วยกำไร" จากฟีเจอร์ ณ จุดเข้า 24 ตัว |
//| ฝึกด้วยข้อมูล 2018-01 ถึง 2024-09-17 (ml_training_code/scripts/ml_final.py) |
//| ฝังไฟล์โมเดลเป็น resource ในตัว EA จึงไม่ต้องคัดลอกไฟล์ไปที่ MQL5\Files     |
//+------------------------------------------------------------------+

#resource "KNARES_Meta.onnx" as uchar g_meta_model_buf[]

#define META_N_FEATURES 24

// ค่าเฉลี่ยและ SD ของ P(win) บนไม้ M15 ที่ปิดก่อน 2024-09-18 (1,386 ไม้, ใช้เฉพาะฟีเจอร์)
// จาก ml_training_code/scripts/check_onnx_models.py ใช้ปรับสเกลในโหมด Size
#define ML_PROB_MEAN 0.4902
#define ML_PROB_SD   0.0677

long   g_meta_handle   = INVALID_HANDLE;
int    g_meta_blocks   = 0;
int    g_meta_passes   = 0;
datetime g_meta_block_until = 0;

bool MetaModelInit()
{
   if(MLMode == ML_MODE_OFF) return true;
   g_meta_handle = OnnxCreateFromBuffer(g_meta_model_buf, ONNX_DEFAULT);
   if(g_meta_handle == INVALID_HANDLE)
   {
      LogError("MetaModel: OnnxCreateFromBuffer failed, err=" + (string)GetLastError() + ". ML disabled, trading continues as Off.");
      return true; // ไม่ล้ม EA ทั้งตัว: gate จะปล่อยผ่านเมื่อโมเดลโหลดไม่ได้
   }
   const long in_shape[]  = {1, META_N_FEATURES};
   const long out_shape[] = {1, 1};
   if(!OnnxSetInputShape(g_meta_handle, 0, in_shape) || !OnnxSetOutputShape(g_meta_handle, 0, out_shape))
   {
      LogError("MetaModel: tensor shape setup failed, err=" + (string)GetLastError());
      OnnxRelease(g_meta_handle);
      g_meta_handle = INVALID_HANDLE;
      return true;
   }
   LogInfo(StringFormat("MetaModel: loaded (24 features -> P(win)). mode=%s gate=%.2f slope=%.2f band=%.2f",
                        EnumToString(MLMode), MetaMinProb, MLSizeSlope, MLSizeBand));
   double min_lot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(MLMode == ML_MODE_SIZE && LotMode == LOT_FIXED && FixedLotSize * (1.0 - MLSizeBand) < min_lot)
      LogWarning(StringFormat("MLSize: FixedLotSize %.2f is too small to scale down (min lot %.2f). Lots are clamped to the minimum; use at least %.2f.",
                              FixedLotSize, min_lot, min_lot / MathMax(0.01, 1.0 - MLSizeBand)));
   return true;
}

void MetaModelDeinit()
{
   if(g_meta_handle != INVALID_HANDLE)
   {
      OnnxRelease(g_meta_handle);
      g_meta_handle = INVALID_HANDLE;
   }
   if(MLMode == ML_MODE_GATE)
      LogInfo(StringFormat("MetaModel: passes=%d blocks=%d", g_meta_passes, g_meta_blocks));
}

/**
 * BuildMetaFeatures: สร้างเวกเตอร์ฟีเจอร์ 24 ตัวตามลำดับเดียวกับตอนฝึก (ml_common.py: DA)
 * ใช้สูตรเดียวกับ SampleExportEntry ใน FeatureExport.mqh เพื่อให้ฟีเจอร์ตอนฝึกกับตอนใช้งานตรงกัน
 */
bool BuildMetaFeatures(const SignalPack &signal, float &f[])
{
   MarketSnapshot s;
   if(!GetMarketSnapshot(signal.symbol, s)) return false;
   ComputeFeatures(signal.symbol, s);

   double atr = s.atr;
   if(atr <= 0.0) return false;
   double ref = (s.ask > 0.0) ? s.ask : s.bid;
   double px  = (signal.direction == SIGNAL_BUY) ? s.ask : s.bid;
   if(px <= 0.0 || ref <= 0.0) return false;
   double point = SymbolInfoDouble(signal.symbol, SYMBOL_POINT);
   double dir   = (signal.direction == SIGNAL_BUY) ? 1.0 : -1.0;
   double bbw   = s.bb_upper - s.bb_lower;
   double dcw   = s.donchian_high - s.donchian_low;
   double bbpos = (bbw > 0.0) ? (px - s.bb_lower) / bbw : 0.5;
   double dcpos = (dcw > 0.0) ? (px - s.donchian_low) / dcw : 0.5;
   double q_dir = (dir > 0) ? signal.smc_buy_quality  : signal.smc_sell_quality;
   double q_opp = (dir > 0) ? signal.smc_sell_quality : signal.smc_buy_quality;

   ArrayResize(f, META_N_FEATURES);
   f[0]  = (float)s.adx;
   f[1]  = (float)s.adx_slope;
   f[2]  = (float)(atr / ref * 1000.0);
   f[3]  = (float)(bbw / atr);
   f[4]  = (float)(dcw / atr);
   f[5]  = (float)(s.vol_median > 0.0 ? (double)s.volume / s.vol_median : 0.0);
   f[6]  = (float)(MathAbs(px - signal.stop_price) / atr);
   f[7]  = (float)(s.spread_points * point / atr);
   f[8]  = (float)signal.smc_zone;
   f[9]  = (float)signal.smc_buy_quality;
   f[10] = (float)signal.smc_sell_quality;
   f[11] = (float)signal.score;
   f[12] = (float)signal.confidence;
   f[13] = (float)((s.ema_fast - s.ema_slow) / atr * dir);
   f[14] = (float)(s.zscore * dir);
   f[15] = (float)(s.htf_trend * dir);
   f[16] = (float)(signal.smc_bias * dir);
   f[17] = (float)q_dir;
   f[18] = (float)q_opp;
   f[19] = (float)((s.rsi - 50.0) * dir);
   f[20] = (float)((bbpos - 0.5) * dir);
   f[21] = (float)((dcpos - 0.5) * dir);
   f[22] = (float)dir;
   f[23] = (float)(signal.engine_name == "TrendEngine" ? 1.0 : 0.0);
   for(int i = 0; i < META_N_FEATURES; i++)
      if(!MathIsValidNumber(f[i])) return false;
   return true;
}

// MetaPredict: คำนวณ P(win) คืน false เมื่อสร้างฟีเจอร์หรือรันโมเดลไม่ได้ (prob_out = -1)
bool MetaPredict(const SignalPack &signal, double &prob_out)
{
   prob_out = -1.0;
   float f[];
   if(!BuildMetaFeatures(signal, f)) return false;
   float out[1];
   if(!OnnxRun(g_meta_handle, ONNX_NO_CONVERSION, f, out)) return false;
   if(!MathIsValidNumber(out[0])) return false;
   prob_out = (double)out[0];
   return true;
}

// MLSizeWeight: ตัวคูณลอตจาก P(win) = clip(1 + slope*z, 1-band, 1+band); p < 0 หมายถึงไม่มีค่าทำนาย -> 1.0
double MLSizeWeight(const double p)
{
   if(p < 0.0) return 1.0;
   double band = MathMax(0.0, MathMin(0.99, MLSizeBand));
   double w = 1.0 + MLSizeSlope * (p - ML_PROB_MEAN) / ML_PROB_SD;
   return MathMax(1.0 - band, MathMin(1.0 + band, w));
}

// MLSizeRound: ปัดลอตเข้าหา step ที่ใกล้ที่สุดในช่วง [min_lot, max_lot] ไม่คืน 0 จึงไม่กลายเป็น gate โดยไม่ตั้งใจ
double MLSizeRound(const double raw_lots, const double step, const double min_lot, const double max_lot)
{
   double lots = MathFloor(raw_lots / step + 0.5 + 1e-9) * step;
   return NormalizeDouble(MathMax(min_lot, MathMin(max_lot, lots)), 8);
}

/**
 * MLSizeOrder: โหมด Size คืนลอตที่ปรับตาม P(win) เปิดทุกไม้เสมอ
 * ลอตฐาน 0.01 ลดลงไม่ได้ (ต่ำสุดของโบรกเกอร์ 0.01) ควรใช้ลอตฐานอย่างน้อย 0.02 และแนะนำ 0.04 เพื่อให้มีหลายระดับ
 */
double MLSizeOrder(const SignalPack &signal, const double base_lots, double &prob_out)
{
   prob_out = -1.0;
   if(MLMode != ML_MODE_SIZE || g_meta_handle == INVALID_HANDLE) return base_lots;
   if(!MetaPredict(signal, prob_out)) return base_lots;
   double step = SymbolInfoDouble(signal.symbol, SYMBOL_VOLUME_STEP);
   double min_lot = SymbolInfoDouble(signal.symbol, SYMBOL_VOLUME_MIN);
   double max_lot = SymbolInfoDouble(signal.symbol, SYMBOL_VOLUME_MAX);
   if(step <= 0.0 || min_lot <= 0.0 || max_lot <= 0.0) return base_lots;
   if(StringFind(signal.symbol, "XAU") >= 0 && MaxLotsPerTradeXAU > 0) max_lot = MathMin(max_lot, MaxLotsPerTradeXAU);
   return MLSizeRound(base_lots * MLSizeWeight(prob_out), step, min_lot, max_lot);
}

/**
 * MetaGatePass: คืน true เมื่อควรเปิดออเดอร์ (ปิดใช้งาน, โมเดลไม่พร้อม หรือ P(win) >= MetaMinProb)
 */
bool MetaGatePass(const SignalPack &signal, double &prob_out)
{
   prob_out = -1.0;
   if(MLMode != ML_MODE_GATE || g_meta_handle == INVALID_HANDLE) return true;
   if(TimeCurrent() < g_meta_block_until) { g_meta_blocks++; return false; }
   if(!MetaPredict(signal, prob_out)) return true;
   if(EnableSampleExport) LogInfo(StringFormat("MetaProb p=%.6f", prob_out));
   if(prob_out >= MetaMinProb) { g_meta_passes++; return true; }
   g_meta_blocks++;
   g_meta_block_until = TimeCurrent() + (datetime)(MetaBlockCooldownMin * 60);
   return false;
}
