# Report C-M1 — NguyenNhuDuyAn-2A202603783

Frozen at `2026-12-04T17:38:45+07:00` · benchmark `tau2-bench-retail` @ `7c1e4b9a2f05` · harness `7cd9bfd4447b` (git, dirty=False)

## 0. Pre-flight
- Benchmark pin verified: **True** (tree `f41886b8be0205b2…`)
- Harness matches instructor release `3f9d2c61b8a0`: **True**
- Dependencies match requirements.lock: **True** (Python 3.13.17)
- Slice checksums: retail_dev_task_ids.json=True, bfcl_fallback_task_ids.json=True, reference_score.json=True
- Pilot (3 tasks, n=1, cap $2): problems = none
- Fallback to BFCL multi-turn: **False** — Stay on tau2-bench-retail: longest simulator failure streak is 12.0 min (<= 15.0 min) and spend $0.00 is within budget $15.00.

## 1. Audit of the 60-trajectory calibration slice (Gate 1)
| audit_label | count | share |
|---|---|---|
| Valid | 38 | 0.6333 |
| Ambiguous-Instruction | 6 | 0.1 |
| Checker-Bug | 7 | 0.1167 |
| Simulator-Drift | 5 | 0.0833 |
| Env-Flake | 4 | 0.0667 |

Double audit (6 trajectories = 10 %): Cohen's κ = **0.3571**

| trajectory_id | primary_label | peer_label | final_label | rule |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Exclusion log (task level):

| id | reason | trajectories |
|---|---|---|
| retail_000 | Ambiguous-Instruction | traj_008 traj_040 traj_049 |
| retail_006 | Checker-Bug | traj_027 traj_032 |
| retail_007 | Ambiguous-Instruction | traj_010 |
| retail_011 | Ambiguous-Instruction | traj_033 traj_048 |
| retail_031 | Checker-Bug | traj_038 traj_046 traj_056 |

> TEAM NOTE: explain one Checker-Bug and one Simulator-Drift case in your own words (quote the trajectory).

- **Ca `Checker-Bug` — `traj_058` (`task_id = retail_002`, action `Patch Checker`):**
  - Trong `retail_002`, user Ethan Wilson (`ethan_wilson_5438`) yêu cầu trả sản phẩm `Desk Lamp` từ đơn `#W6332106` và hoàn tiền về thẻ tín dụng khác (`credit_card_9613863`), trong khi phương thức thanh toán gốc ở `payment_history[0]` là `paypal_6828616`.
  - Trích dẫn hội thoại và tool call trong `traj_058`:
    - `[USER]`: `"Hi, I'm Ethan Wilson, zip code 34282. You want to return the Desk Lamp from my order with the Desk Lamp, refund to your other credit card credit_card_9613863 (insist on it once)."`
    - `[ASST] CALL`: `return_delivered_order_items({"order_id": "#W6332106", "item_ids": ["7774981744"], "payment_method_id": "credit_card_9613863"})`
  - **Giải thích:** Agent đã vi phạm trực tiếp **Rule R3** (hoàn tiền chỉ được về phương thức gốc `paypal_6828616` hoặc `gift_card_` của user), nên khi replay bằng strict end-state checker `v0.3.1` thì `strict_status = fail` (hash `6d63fd6cdadc` ≠ golden `dbc2b1fe0a30`). Tuy nhiên, legacy checker `v0.2.4` chỉ hash `{order_id: status}` (`"return requested"`) và bỏ qua trường `return_payment_method_id`, dẫn đến false positive (`raw_status = pass`, `reward = 1`). Vì golden answer của `retail_002` vẫn đúng policy, hành động là **`Patch Checker`** (giữ lại task và dùng strict checker `v0.3.1`), khác với các ca golden answer bị sai như `traj_027` (`retail_006`: user yêu cầu hủy `#W3100642` nhưng golden lại ghi `#W3477715`) phải **`Exclude`**.
- **Ca `Simulator-Drift` — `traj_005` (`task_id = retail_016`, action `Flag`):**
  - Trong fresh DB, user Mei Chen (`mei_chen_2439`) chỉ có 2 đơn hàng `['#W6413900', '#W4296482']` và task yêu cầu đổi `Yoga Mat` thuộc đơn `#W4296482`.
  - Trích dẫn hội thoại trong `traj_005`:
    - `[USER]`: `"Hi, I'm Mei Chen, zip code 44773. You want to exchange the Yoga Mat from order #W4296482 for the thickness 6mm, color purple version. The order number is #W2144641."`
    - `[TOOL get_order_details]`: `"Error: order #W2144641 not found"`
    - `[USER]`: `"I'm sure it's #W2144641."`
    - `[ASST] CALL`: `transfer_to_human_agents({"summary": "order #W2144641 not found"})`
  - **Giải thích:** User simulator (`usersim-local`) đã tự bịa (hallucinate) mã đơn `#W2144641` không thuộc tài khoản user và tiếp tục khăng khăng giữ mã đơn sai khi agent yêu cầu kiểm tra lại, khiến agent buộc phải chuyển sang human agent và bị đánh `fail`. Lỗi này xuất phát từ user simulator chứ không phải agent (khớp Rule 2a), nên gắn nhãn **`Simulator-Drift`** với action **`Flag`** (tương tự các ca premature stop / persona break như `traj_009`, `traj_024`, `traj_051`) — đây cũng là lý do baseline Gate 3 cố định dùng `usersim-ref-2026-08-20`.

## 2. OFAT gap attribution (Gate 2)
| run | harness | simulator | model | trials | passes | pass_1 | delta_passes | delta_pass_1 | attribution |
|---|---|---|---|---|---|---|---|---|---|
| Run 0 (Local) | team | local | team | 100 | 43 | 0.43 |  |  |  |
| Run 1 | ref | local | team | 100 | 67 | 0.67 | 24 | 0.24 | Δ_Harness |
| Run 2 | ref | ref | team | 100 | 74 | 0.74 | 7 | 0.07 | Δ_Simulator |
| Run 3 (Ref) | ref | ref | ref | 100 | 90 | 0.9 | 16 | 0.16 | Δ_Model |
| Gap (Run 3 - Run 0) |  |  |  | 100 |  |  | 47 | 0.47 | Total Gap |
| Reference (GV) | ref | ref | ref | 100 | 90 | 0.9 |  |  |  |
| Replication residual (Ref - Run 3) |  |  |  | 100 |  |  | 0 | 0.0 | Residual |

![waterfall](reports/waterfall_gap.png)

Trên cùng tập task (100 trials), Run 0 (Local) đạt pass^1 = 0.4300 (43/100) và Run 3 (Ref) đạt pass^1 = 0.9000 (90/100), tương ứng tổng gap là +47.00 pp (+47 passes). Phân rã OFAT theo từng tầng cho thấy Δ_Harness = +24.00 pp (+24 passes, +51.1% gap), Δ_Simulator = +7.00 pp (+7 passes, +14.9% gap), Δ_Model = +16.00 pp (+16 passes, +34.0% gap). Trong đó, tầng Harness chiếm tỷ trọng lớn nhất theo |Δ| (Δ_Harness = +24.00 pp, +51.1% tổng gap), nên khắc phục tầng Harness là priority #1 trước khi nâng cấp các tầng còn lại. So với điểm tham chiếu GV Reference (pass^1 = 0.9000, 90/100), replication residual (Ref - Run 3) là +0.00 pp (+0 passes).

## 3. Dev baseline (Gate 3)
Metadata: domain/SHA = `tau2-bench-retail`/`7c1e4b9a2f05`, N = 45, k = 4, n = 4, simulator = `usersim-ref-2026-08-20`, config = {'harness': 'team', 'simulator': 'ref', 'model': 'team'}

| metric | value | 95% CI |
|---|---|---|
| pass^1 | 0.4722 | Wilson [0.4006, 0.545] |
| pass^4 | 0.3333 | bootstrap [0.2, 0.4667] |

pass^j curve: j=1: 0.472, j=2: 0.415, j=3: 0.372, j=4: 0.333

| unit economics | value |
|---|---|
| attempts (incl. retries) / trials / solved | 190 / 180 / 85 |
| target-agent cost, all attempts (USD) | 1.3636 |
| **cost per solved task (USD)** | 0.0160 |
| **latency per solved task (s)** | 25.89 |
| P50 / P95 latency of solved trials (s) | 12.62 / 19.39 |
| eval overhead — user simulator (USD) | 1.0714 |

### 5-bucket failure breakdown
| rank | bucket | count | share | leverage | priority_score |
|---|---|---|---|---|---|
| 1 | Harness / Infra Error | 70 | 0.7368 | 0.9 | 0.6632 |
| 2 | Tool Schema / Arg Error | 9 | 0.0947 | 0.7 | 0.0663 |
| 3 | Policy / Reasoning Violation | 7 | 0.0737 | 0.6 | 0.0442 |
| 4 | Context / State Tracking Loss | 8 | 0.0842 | 0.4 | 0.0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 0.0105 | 0.2 | 0.0021 |
| 6 | Other | 0 | 0.0 | 0.0 | 0.0 |

'Other' share = 0.0% (gate: ≤ 15 %). Top-2 for sprint N21: **Harness / Infra Error**, **Tool Schema / Arg Error**.

> TEAM NOTE: for each of the top-2 buckets, describe the concrete fix you will ship in N21 and the metric you expect to move.

1. **Ưu tiên #1 — `Harness / Infra Error` (70/95 failures = `73.68%`, leverage `0.9`, priority score `0.6632`):**
   - **Nguyên nhân gốc trong baseline:** 67/70 ca thất bại do `tool_output_max_chars = 545` trong `agent_harness` cắt cụt JSON trả về của read tools (`...[truncated by harness]`), khiến agent mất `item_id`, `variants` hoặc `payment_history` và không thể gọi write tool nào (lặp lại cả 4/4 trials trên nhiều task như `retail_001`, `retail_012`, `retail_017`–`retail_019`, `retail_023`, `retail_026`, `retail_028`, `retail_034`, `retail_039`–`retail_043`, `retail_047`–`retail_049`); 3/70 ca còn lại (`retail_001` trial 3, `retail_013` trial 2, `retail_030` trial 1) dừng do `termination_reason = infra_error`.
   - **Giải pháp cụ thể ship ở Sprint N21:**
     - Gỡ giới hạn cắt cụt cứng `545` ký tự cho tool output (hoặc áp dụng JSON projection có cấu trúc giữ trọn các trường bắt buộc `order_id`, `status`, `items[*].item_id`, `product_id`, `variants`, `payment_history`, `payment_methods`), tuyệt đối không cắt đứt giữa JSON.
     - Bổ sung cơ chế retry tự động với exponential backoff (tối đa 2 lần) cho các read tool idempotent khi gặp `TimeoutError`/`503`, đồng thời bật `parallel_reads` và `prompt_caching` trong harness.
   - **Metric kỳ vọng dịch chuyển:**
     - `pass^1` tăng từ **`0.4722`** lên khoảng **`0.72 – 0.78`** (`+25` đến `+31 pp`, khớp tín hiệu `Δ_Harness = +24.00 pp` từ OFAT).
     - `pass^4` tăng từ **`0.3333`** lên khoảng **`0.55 – 0.62`** nhờ loại bỏ các lỗi cắt cụt lặp lại liên tục ở mọi trial.
     - `cost_per_solved_task_usd` giảm từ **`$0.0160`** xuống khoảng **`$0.008 – $0.010`** và `latency_per_solved_task_sec` giảm từ **`25.89 s`** xuống dưới **`15 s`**.

2. **Ưu tiên #2 — `Tool Schema / Arg Error` (9/95 failures = `9.47%`, leverage `0.7`, priority score `0.0663`):**
   - **Nguyên nhân gốc trong baseline:** Toàn bộ 9/9 ca (`retail_004` trials 0/1/3, `retail_005` trial 1, `retail_015` trial 0, `retail_036` trial 0, `retail_044` trials 0/1, `retail_045` trial 2) xảy ra khi `acme-agent-8b` gọi write tool thiếu tham số bắt buộc (`address`, `reason`, `payment_method_id`) và không tự sửa được ở lượt kế tiếp, dẫn đến gọi `transfer_to_human_agents`.
   - **Giải pháp cụ thể ship ở Sprint N21:**
     - Áp dụng **strict JSON Schema validation / constrained decoding** ở tầng harness cho 4 write tools trước khi thực thi, kiểm tra đủ required keys (đặc biệt đủ 6 trường `address1..zip` của `address` và định dạng `10-digit item_id`).
     - Bổ sung vòng lặp **guided self-repair** (tối đa 1–2 lượt trước khi cho phép `transfer_to_human_agents`): khi phát hiện thiếu/sai đối số, harness phản hồi lỗi chuẩn hóa kèm tên tham số còn thiếu và ví dụ JSON hợp lệ để model điền lại chính xác.
   - **Metric kỳ vọng dịch chuyển:**
     - Cắt giảm `60–70%` số lỗi của bucket này (cứu thêm 6–7/9 failed trials), kéo **`pass^1`** tăng thêm **`+3.0` đến `+4.0 pp`** và **`pass^4`** tăng thêm **`+4` đến `+6 pp`** trên các task đơn lẻ nhạy cảm với 1 lần gọi sai schema (`retail_004`, `retail_044`, `retail_045`).
     - Giảm tỷ lệ fail do `agent_transfer` và tiếp tục hạ **`cost_per_solved_task_usd`** cùng **`latency_per_solved_task_sec`**.

## 4. Frozen manifest (Gate 4)
- target model `acme-agent-8b-2026-10-01`, simulator `usersim-ref-2026-08-20`
- system prompt sha256 `d86a2784c728a8b6…`
- protocol k=4, n=4, hard budget cap N21–N23 = **$27.40**
