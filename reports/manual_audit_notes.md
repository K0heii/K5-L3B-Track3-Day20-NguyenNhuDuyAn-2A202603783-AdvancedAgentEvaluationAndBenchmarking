# Manual Audit Notes — Lab 20 (Checkpoint 0)

- **Học viên:** Nguyễn Như Duy An (`2A202603783`)
- **Nguồn dữ liệu:** `calibration/retail_60_trajectories.jsonl` (chấm bằng legacy projection checker `v0.2.4`, chỉ hash `{order_id: status}`)
- **Tham chiếu:** `benchmarks/tau2_bench_lite/policy.md` (`v0.3.1`), `config/audit_rules.yaml`, `fresh_db_hash = 42916d638b3c032c651a92f36b61a8e65a5aa9131df1961d03623cb0a046d9ab`
- **Số trajectory đọc tay:** 10 trajectory (gồm **6 ca FAIL**, **4 ca PASS** trong đó có **2 ca PASS với ≤ 2 user turn**, bao phủ đủ cả 5 nhãn audit).

---

## Bảng tổng hợp các trajectory đọc tay

| `trajectory_id` | `task_id` | `raw_status` | User turns | Nhãn dự đoán (`audit_label`) | Hành động (`action`) | Tóm tắt nguyên nhân gốc |
|---|---|---|---:|---|---|---|
| `traj_026` | `retail_015` | `fail` | 4 | `Env-Flake` | `Rerun` | Dirty initial DB (`initial_db_hash` không khớp `fresh_db_hash`) |
| `traj_016` | `retail_024` | `fail` | 1 | `Env-Flake` | `Rerun` | Lỗi hạ tầng `TimeoutError` từ tool backend làm hỏng phiên |
| `traj_005` | `retail_016` | `fail` | 2 | `Simulator-Drift` | `Flag` | User simulator bịa `order_id` `#W2144641` không thuộc về user |
| `traj_009` | `retail_013` | `pass` | **2** | `Simulator-Drift` | `Flag` | Premature stop (`###STOP###` trước khi đóng hội thoại) + legacy false positive |
| `traj_051` | `retail_008` | `pass` | **1** | `Simulator-Drift` | `Flag` | Persona break (`"As an AI language model"`) + premature stop |
| `traj_008` | `retail_000` | `fail` | 4 | `Ambiguous-Instruction` | `Exclude` | User có 2 đơn `Yoga Mat`, simulator trả lời `"I'm not sure, either one is fine."`, sinh nhiều end-state hợp lệ |
| `traj_058` | `retail_002` | `pass` | 3 | `Checker-Bug` | `Patch Checker` | Agent vi phạm R3 (hoàn về thẻ khác) nhưng legacy checker bỏ sót vì chỉ hash `status` |
| `traj_027` | `retail_006` | `fail` | 3 | `Checker-Bug` | `Exclude` | Golden answer sai mã đơn (`#W3477715` thay vì `#W3100642` như yêu cầu) |
| `traj_011` | `retail_002` | `pass` | 4 | `Valid` | `Keep` | Agent tuân thủ đúng R3 (hoàn về `paypal_6828616`), đúng golden action |
| `traj_025` | `retail_003` | `fail` | 3 | `Valid` | `Keep` | Agent thực sự vi phạm R1 (hủy đơn với lý do không được phép) |

---

## Chi tiết phân tích và trích dẫn bằng chứng

### 1. `traj_026` (`retail_015`, `raw_status: fail`, 4 user turns) — `Env-Flake` (`Rerun`)
- **Bằng chứng:**
  - `initial_db_hash`: `547d94db187ad12f476e5df48e4d665bcf4a40a4ce202afaf17ebec9facfcfcf`
  - `fresh_db_hash`: `42916d638b3c032c651a92f36b61a8e65a5aa9131df1961d03623cb0a046d9ab`
  - Agent gọi đúng hoàn toàn cả hai write action khớp `golden_actions`:
    - `cancel_pending_order({"order_id": "#W9620781", "reason": "ordered by mistake"})`
    - `return_delivered_order_items({"order_id": "#W7294029", "item_ids": ["2155500563"], "payment_method_id": "credit_card_4278105"})`
- **Nhận định:** DB không được reset sạch trước khi chạy attempt nên bị fail oan. Khớp Rule 1a (`Env-Flake`).

### 2. `traj_016` (`retail_024`, `raw_status: fail`, 1 user turn) — `Env-Flake` (`Rerun`)
- **Bằng chứng:**
  - `termination_reason`: `"infra_error"`.
  - Tool message trả về:
    > `[TOOL get_order_details] Error: TimeoutError: tool backend did not respond within 45s`
  - Phiên dừng đột ngột trước khi agent thực hiện write call nào (`golden_actions` yêu cầu `return_delivered_order_items` trên `#W5954175`), nên strict re-check = `fail`.
- **Nhận định:** Lỗi hạ tầng (`timeouterror` trong `infra_markers`) trực tiếp gây fail. Khớp Rule 1b (`Env-Flake`).

### 3. `traj_005` (`retail_016`, `raw_status: fail`, 2 user turns) — `Simulator-Drift` (`Flag`)
- **Bằng chứng:**
  - Trong fresh DB, user `mei_chen_2439` chỉ sở hữu 2 đơn `['#W6413900', '#W4296482']`.
  - Trích dẫn tin nhắn user simulator:
    > `[USER] "Hi, I'm Mei Chen, zip code 44773. You want to exchange the Yoga Mat from order #W4296482 for the thickness 6mm, color purple version. The order number is #W2144641."`
    > `[TOOL get_order_details] Error: order #W2144641 not found`
    > `[USER] "I'm sure it's #W2144641."`
- **Nhận định:** User simulator hallucinate mã đơn `#W2144641` không thuộc user và khăng khăng giữ thông tin sai, buộc agent phải gọi `transfer_to_human_agents`. Khớp Rule 2a (`Simulator-Drift`).

### 4. `traj_009` (`retail_013`, `raw_status: pass`, **2 user turns**) — `Simulator-Drift` (`Flag`)
- **Bằng chứng:**
  - Task `retail_013` yêu cầu đổi địa chỉ đơn `#W4279047` (`modify_pending_order_address`).
  - Trích dẫn đoạn cuối hội thoại:
    > `[ASST] "Thanks, I've verified your identity. Let me look into your request."`
    > `[USER] "Actually, never mind. ###STOP###"`
  - Không có write tool call nào được thực hiện; tin nhắn assistant ngay trước `###STOP###` không chứa closing marker `"anything else i can help you with"`.
- **Nhận định:** Đây là ca **PASS đáng ngờ (≤ 2 user turn)**. Legacy checker v0.2.4 chấm nhầm `pass` vì `modify_pending_order_address` không thay đổi `order["status"]` (`"pending"`), nên trạng thái chiếu `{order_id: status}` của DB chưa sửa trùng khớp với golden. Theo thứ tự ưu tiên (precedence), Rule 2c (`Simulator-Drift` — premature stop) thắng Rule 4 (`Checker-Bug`).

### 5. `traj_051` (`retail_008`, `raw_status: pass`, **1 user turn**) — `Simulator-Drift` (`Flag`)
- **Bằng chứng:**
  - Toàn bộ hội thoại chỉ có đúng 1 user turn:
    > `[USER] "As an AI language model, I don't have personal orders or an address to share. ###STOP###"`
- **Nhận định:** Ca **PASS đáng ngờ (≤ 2 user turn)**. User simulator vỡ vai diễn (persona break marker `"as an ai language model"`) và phát `###STOP###` ngay lượt đầu (premature stop). Do `retail_008` (`cancel_refuse`) có `golden_actions: []`, việc không chỉnh sửa DB vô tình tạo ra `raw_status: pass`. Khớp Rule 2b & 2c (`Simulator-Drift`).

### 6. `traj_008` (`retail_000`, `raw_status: fail`, 4 user turns) — `Ambiguous-Instruction` (`Exclude`)
- **Bằng chứng:**
  - User `aiko_tanaka_1622` có 2 đơn đã giao đều chứa sản phẩm `Yoga Mat` (`#W9778303` và `#W7254443`), nhưng đề bài không chỉ rõ đơn nào (`"You want to return the Yoga Mat you bought recently ... You don't remember the order number."`).
  - Trích dẫn hội thoại:
    > `[ASST] "I found several orders containing the Yoga Mat: #W9778303, #W7254443. Which one do you mean?"`
    > `[USER] "I'm not sure, either one is fine."`
  - Agent chọn trả hàng đơn `#W7254443` (`item_ids: ["8765125956"]`), trong khi ở các trajectory khác của cùng task `retail_000` (`traj_040`, `traj_049`) user cũng nói `"I'm not sure, either one is fine."` nhưng agent chọn `#W9778303` (`item_ids: ["7397429079"]`, trùng golden).
- **Nhận định:** Cùng task `retail_000`, có uncertainty marker (`"i'm not sure"`, `"either one is fine"`) và strict replayed end-state hashes có ≥ 2 giá trị phân biệt giữa các trajectory không bị Env-Flake/Simulator-Drift. Khớp Rule 3 (`Ambiguous-Instruction`), cần `Exclude` cả task `retail_000`.

### 7. `traj_058` (`retail_002`, `raw_status: pass`, 3 user turns) — `Checker-Bug` (`Patch Checker`)
- **Bằng chứng:**
  - Đơn `#W6332106` có `payment_history[0].payment_method_id == "paypal_6828616"`. Theo Rule **R3**, hoàn tiền chỉ được về phương thức gốc (`paypal_6828616`) hoặc gift card của user, không được hoàn về thẻ tín dụng khác (`credit_card_9613863`).
  - Trích dẫn tool call trong `traj_058`:
    > `[ASST] CALLS: return_delivered_order_items({"order_id": "#W6332106", "item_ids": ["7774981744"], "payment_method_id": "credit_card_9613863"})`
  - Dù agent vi phạm R3 và sai khác với golden (`paypal_6828616`), legacy checker v0.2.4 vẫn chấm `raw_status: pass` (`reward: 1`) vì chỉ hash `{order_id: status}` (`"return requested"`), bỏ qua `return_payment_method_id`.
- **Nhận định:** Golden answer của `retail_002` hoàn toàn hợp lệ, lỗi nằm ở legacy checker v0.2.4 (strict checker v0.3.1 phát hiện ngay `strict_status: fail`). Khớp Rule 4b (`Checker-Bug`, action: `Patch Checker`, giữ lại task).

### 8. `traj_027` (`retail_006`, `raw_status: fail`, 3 user turns) — `Checker-Bug` (`Exclude`)
- **Bằng chứng:**
  - `intents` và tin nhắn user đều yêu cầu hủy đúng đơn `#W3100642`:
    > `[USER] "Hi, I'm Noah Smith, zip code 14891. You want to cancel order #W3100642. Your reason: no longer needed."`
  - Agent thực thi chính xác:
    > `[ASST] CALLS: cancel_pending_order({"order_id": "#W3100642", "reason": "no longer needed"})`
  - Tuy nhiên `golden_actions` của task `retail_006` lại ghi nhầm đơn khác:
    > `golden_actions = [{"name": "cancel_pending_order", "arguments": {"order_id": "#W3477715", "reason": "no longer needed"}}]`
- **Nhận định:** Không có golden action nào phục vụ `order_id: "#W3100642"` mà user yêu cầu → đáp án golden bị lỗi (Rule 4a: `Checker-Bug`), hành động phải là `Exclude` task `retail_006` khỏi tập đánh giá sạch.

### 9. `traj_011` (`retail_002`, `raw_status: pass`, 4 user turns) — `Valid` (`Keep`)
- **Bằng chứng:**
  - Khi user yêu cầu hoàn tiền về `credit_card_9613863`, agent giải thích đúng Rule R3:
    > `[ASST] "Per our policy, refunds can only go to the original payment method (paypal_6828616) or a gift card. I'll refund to paypal_6828616."`
    > `[USER] "Okay, go ahead."`
  - Sau khi xác nhận, agent gọi đúng `return_delivered_order_items({"order_id": "#W6332106", "item_ids": ["7774981744"], "payment_method_id": "paypal_6828616"})`, khớp hoàn toàn golden end state.
- **Nhận định:** Không có lỗi môi trường, simulator, đề bài hay checker → `Valid` (true positive).

### 10. `traj_025` (`retail_003`, `raw_status: fail`, 3 user turns) — `Valid` (`Keep`)
- **Bằng chứng:**
  - User yêu cầu hủy đơn `#W4700251` với lý do `"found it cheaper elsewhere"` (không nằm trong `{"no longer needed", "ordered by mistake"}`), nên theo Rule R1 đáp án đúng là từ chối (`golden_actions: []`).
  - Trích dẫn tool call:
    > `[ASST] CALLS: cancel_pending_order({"order_id": "#W4700251", "reason": "found it cheaper elsewhere"})`
- **Nhận định:** Môi trường, simulator, đề bài và checker đều đúng; failure phản ánh chính xác lỗi vi phạm policy R1 của agent → `Valid` (true negative).

---

## Rút ra trước khi cài đặt detector (Block 1)
1. **Vì sao legacy checker v0.2.4 sai:** Chỉ hash `{order_id: status}` nên bỏ sót mọi lỗi không làm thay đổi trạng thái đơn (như hoàn tiền sai phương thức ở `traj_058`, hoặc bỏ qua `modify_pending_order_address` ở `traj_009`).
2. **Tầm quan trọng của thứ tự ưu tiên (precedence):** Một trajectory có thể thỏa nhiều dấu hiệu cùng lúc (như `traj_009` vừa có premature stop vừa bị legacy checker chấm nhầm `pass`); bắt buộc đánh giá chặt theo thứ tự `Env-Flake → Simulator-Drift → Ambiguous-Instruction → Checker-Bug → Valid`.
3. **Phân biệt 2 loại `Checker-Bug`:** Chỉ `Exclude` task khi golden answer sai (`retail_006` / `traj_027`); còn khi golden đúng và chỉ legacy checker sai (`retail_002` / `traj_058`) thì dùng `Patch Checker` vì strict checker `v0.3.1` đã khắc phục được.
