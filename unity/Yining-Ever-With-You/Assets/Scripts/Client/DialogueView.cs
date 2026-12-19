using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem.UI;
using UnityEngine.UI;

namespace Yining
{
    /// <summary>普通面板只负责显示与收集输入。所有操作委托给同一个 YiningClient。</summary>
    public sealed class DialogueView : MonoBehaviour
    {
        [SerializeField] YiningClient client;
        [SerializeField] YiningPlayer controls;
        [SerializeField] Camera view;
        Canvas canvas;
        RectTransform root, memory, pause, debug;
        InputField input, edit;
        Text subtitle, status, banner, target, info, details, count, prompt, listenText, cursor;
        Button send, listen, change, remove, clear, back, next;
        Font font;
        MemoryItem[] items = Array.Empty<MemoryItem>();
        int index;
        bool confirming, eraseAll;
        bool resetPending;
        Text menuMessage;
        string seen, validation = "";
        readonly List<Button> buttons = new();
        static readonly Color Ink = new(.12f, .13f, .18f, .95f);
        static readonly Color Plum = new(.53f, .21f, .26f, 1);
        static readonly Color Paper = new(1, .96f, .88f, 1);
        static readonly Color Gold = new(1f, .8f, .57f, 1);
        static readonly Color Sea = new(.19f, .39f, .38f, 1);
        public bool Ready { get; private set; }
        bool Modal => memory.gameObject.activeSelf || pause.gameObject.activeSelf;
        public bool BlocksMovement => Ready && (input.isFocused || Modal);

        public void Initialize(YiningClient coordinator, YiningPlayer rig, Camera camera)
        {
            client = coordinator;
            controls = rig;
            view = camera;
        }

        void Start()
        {
            if (!EventSystem.current)
            {
                var events = new GameObject("UI input", typeof(EventSystem), typeof(InputSystemUIInputModule));
                events.transform.SetParent(transform, false);
                events.GetComponent<InputSystemUIInputModule>().inputOverride = events.AddComponent<YiningIme>();
            }
            font = Font.CreateDynamicFontFromOSFont(new[] { "Microsoft JhengHei UI", "Microsoft YaHei UI",
                "Microsoft JhengHei", "Microsoft YaHei", "Noto Sans CJK TC", "Arial" }, 24);
            var node = new GameObject("Dialogue", typeof(RectTransform), typeof(Canvas),
                typeof(CanvasScaler), typeof(GraphicRaycaster));
            root = node.GetComponent<RectTransform>();
            root.SetParent(transform, false);
            canvas = node.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = node.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(1280, 720);
            scaler.matchWidthOrHeight = 0;
            BuildChat();
            BuildJournal();
            BuildMenu();
            if (Debug.isDebugBuild) BuildDebug();
            client.Cleared += ResetView;
            Ready = true;
        }

        static RectTransform Rect(Transform parent, string name, float x, float y, float w, float h, float anchor = .5f)
        {
            var r = new GameObject(name, typeof(RectTransform)).GetComponent<RectTransform>();
            r.SetParent(parent, false);
            r.anchorMin = r.anchorMax = new Vector2(.5f, anchor);
            r.sizeDelta = new Vector2(w, h);
            r.anchoredPosition = new Vector2(x, y);
            return r;
        }

        static RectTransform Panel(Transform parent, string name, float x, float y, float w, float h,
            Color color, float anchor = .5f)
        {
            var t = Rect(parent, name, x, y, w, h, anchor);
            t.gameObject.AddComponent<Image>().color = color;
            return t;
        }

        Text Label(Transform parent, string text, float x, float y, float w, float h, int size, Color color,
            TextAnchor align = TextAnchor.MiddleCenter)
        {
            var line = Rect(parent, "Text", x, y, w, h).gameObject.AddComponent<Text>();
            line.font = font;
            line.fontSize = size;
            line.color = color;
            line.supportRichText = false;
            line.alignment = align;
            line.raycastTarget = false;
            line.text = text;
            return line;
        }

        Button Btn(Transform parent, string title, float x, float y, float w, Color background, Action run)
        {
            var t = Panel(parent, title, x, y, w, 40, background);
            var button = t.gameObject.AddComponent<Button>();
            button.targetGraphic = t.GetComponent<Image>();
            button.navigation = new Navigation { mode = Navigation.Mode.None };
            Label(t, title, 0, 0, w - 4, 36, 18, Paper);
            button.onClick.AddListener(() => run());
            buttons.Add(button);
            return button;
        }

        InputField Field(Transform parent, string hint, float x, float y, int width)
        {
            var box = Panel(parent, "Text entry", x, y, width, 40, Paper);
            var field = box.gameObject.AddComponent<InputField>();
            field.targetGraphic = box.GetComponent<Image>();
            field.textComponent = Label(box, "", 0, 0, width - 22, 36, 19, Ink, TextAnchor.MiddleLeft);
            field.placeholder = Label(box, hint, 0, 0, width - 22, 36, 17, new Color(.38f, .38f, .42f), TextAnchor.MiddleLeft);
            field.characterLimit = 600;
            return field;
        }

        void BuildChat()
        {
            var header = Panel(root, "Mode", -365, -38, 510, 40, Ink, 1);
            banner = Label(header, "", 0, 0, 484, 38, 16, Paper, TextAnchor.MiddleLeft);
            var top = Rect(root, "Tools", 496, -38, 248, 40, 1);
            Btn(top, "記憶   F2", -62, 0, 116, Sea, ToggleMemory);
            Btn(top, "選單   Esc", 62, 0, 116, Ink, ToggleMenu);
            var bar = Panel(root, "Conversation", 0, 74, 1060, 122, Ink, 0);
            Label(bar, "沈以寧", -463, 27, 104, 40, 23, Gold);
            subtitle = Label(bar, "", 0, 28, 788, 58, 20, Paper, TextAnchor.MiddleLeft);
            status = Label(bar, "", 460, 28, 118, 50, 16, Gold);
            input = Field(bar, "按 T 或點選輸入，Enter 送出。試試「一起看第一本書吧」", -156, -29, 714);
            input.onSubmit.AddListener(_ => Submit());
            send = Btn(bar, "送出", 253, -29, 88, Plum, Submit);
            listen = Btn(bar, "說話", 362, -29, 114, Sea, () =>
            {
                if (client.State == DialogueState.Listening) client.EndListening();
                else client.BeginListening();
            });
            listenText = listen.GetComponentInChildren<Text>();
            Btn(bar, "打斷", 471, -29, 84, Plum, client.CancelTurn);
            var selected = Panel(root, "Selection", 0, -39, 206, 38, Ink, 1);
            selected.GetComponent<Image>().raycastTarget = false;
            target = Label(selected, "", 0, 0, 198, 38, 17, Paper);
            cursor = Label(root, "+", 0, 0, 40, 40, 28, Gold);
        }

        void BuildMenu()
        {
            pause = Panel(root, "Pause", 0, 20, 690, 426, Ink);
            Label(pause, "操作說明", 0, 158, 630, 58, 29, Gold);
            Label(pause, "WASD 移動，右鍵拖曳轉向，Home 回到桌前。\n左鍵選物，八秒內說「那個」。F6 切換 XR 模擬，空白鍵選取準星物品。\n按住 V 再放開，確認轉錄後送出。模擬語音只使用固定文字和提示音。\nPCVR 右手扳機選取、握把說話，左搖桿轉向，左主鍵選單。",
                0, 43, 606, 180, 19, Paper, TextAnchor.MiddleLeft);
            Btn(pause, "繼續", -240, -109, 142, Sea, ToggleMenu);
            Btn(pause, "管理記憶", -80, -109, 142, Sea, () => { ToggleMenu(); ToggleMemory(); });
            Btn(pause, "重設存檔", 80, -109, 142, Plum, () => _ = ResetSave());
            Btn(pause, "離開", 240, -109, 142, Plum, () =>
            {
                client.CancelTurn();
#if UNITY_EDITOR
                UnityEditor.EditorApplication.isPlaying = false;
#else
                Application.Quit();
#endif
            });
            menuMessage = Label(pause, "", 0, -170, 630, 42, 16, Gold);
            pause.gameObject.SetActive(false);
        }

        void BuildJournal()
        {
            memory = Panel(root, "Memories", 0, 25, 764, 436, Ink);
            Label(memory, "共同記憶", -270, 166, 174, 50, 27, Gold);
            count = Label(memory, "", 0, 166, 180, 40, 17, Paper);
            Btn(memory, "關閉", 301, 166, 110, Plum, ToggleMemory);
            details = Label(memory, "", 0, 70, 680, 125, 18, Paper, TextAnchor.MiddleLeft);
            edit = Field(memory, "新的偏好，例如紅茶", -83, -18, 515);
            change = Btn(memory, "更正偏好", 262, -18, 149, Sea, () => _ = Load(index, value: edit.text));
            back = Btn(memory, "上一筆", -263, -80, 148, Sea, () => Show(index - 1));
            next = Btn(memory, "下一筆", -90, -80, 148, Sea, () => Show(index + 1));
            remove = Btn(memory, "刪除這筆", 90, -80, 148, Plum, () => Confirm(false));
            clear = Btn(memory, "清空記憶", 263, -80, 148, Plum, () => Confirm(true));
            prompt = Label(memory, "", 0, -147, 704, 76, 17, Gold);
            memory.gameObject.SetActive(false);
        }

        void BuildDebug()
        {
            debug = Panel(root, "Developer", -395, 15, 440, 436, Ink);
            Label(debug, "DEVELOPER     F3", 0, 184, 400, 40, 19, Gold);
            info = Label(debug, "", 0, 58, 396, 190, 15, Paper, TextAnchor.UpperLeft);
            Btn(debug, "Trace", -132, -68, 119, Sea, () => _ = client.ReadTrace());
            Btn(debug, "偏好", 0, -68, 119, Sea, () => client.Submit("我喜歡烏龍茶"));
            Btn(debug, "推薦", 132, -68, 119, Sea, () => client.Submit("推薦喝什麼？"));
            Btn(debug, "看書", -132, -118, 119, Sea, () => client.Submit("一起看第一本書吧"));
            Btn(debug, "切換燈", 0, -118, 119, Sea, () => client.Submit("切換燈"));
            Btn(debug, "失敗目標", 132, -118, 119, Plum, () => _ = TryInvalidTarget());
            Btn(debug, "打招呼", -132, -168, 119, Sea, () => client.Submit("你好"));
            Btn(debug, "生氣", 0, -168, 119, Plum, () => client.Submit("我在遊戲裡故意違反了我們的約定"));
            Btn(debug, "關閉", 132, -168, 119, Plum, ToggleDebug);
            debug.gameObject.SetActive(false);
        }

        async Task TryInvalidTarget()
        {
            if (client.Busy) return;
            var action = new PlannedAction { action_id = "dev", target_id = "missing", type = "inspect", timeout_seconds = 1 };
            var result = await client.World.ExecuteAsync(action, client.WorldRevision, default);
            validation = result.reason_code;
        }

        // WH review UI v1
        string whShownId = "";
        void Submit()
        {
            if (!Modal && client.SubmitReviewed(input.text, whShownId))
            {
                input.text = "";
                input.DeactivateInputField();
                EventSystem.current?.SetSelectedGameObject(null);
            }
        }

        async Task ResetSave()
        {
            if (client.Busy) return;
            if (!resetPending)
            {
                resetPending = true;
                menuMessage.text = "再按一次「重設存檔」刪除當前存檔與記憶。此操作無法復原。";
                return;
            }
            resetPending = false;
            bool ok = await client.ResetProfile(true);
            if (this) menuMessage.text = ok ? "已重設 Agent 存檔。重新載入場景可復原物品。" : client.Error;
        }

        public void ToggleMenu()
        {
            if (memory.gameObject.activeSelf) { ToggleMemory(); return; }
            if (debug) debug.gameObject.SetActive(false);
            if (client.Busy) client.CancelTurn();
            resetPending = false;
            menuMessage.text = "選單開啟期間暫停輸入與移動，場景仍持續運作。";
            pause.gameObject.SetActive(!pause.gameObject.activeSelf);
        }

        public void ToggleDebug()
        {
            if (debug && !Modal) debug.gameObject.SetActive(!debug.gameObject.activeSelf);
        }

        public void FocusInput() { if (!client.Busy && !Modal) input.ActivateInputField(); }

        public void ToggleMemory()
        {
            if (client.Busy || pause.gameObject.activeSelf) return;
            if (debug) debug.gameObject.SetActive(false);
            memory.gameObject.SetActive(!memory.gameObject.activeSelf);
            items = Array.Empty<MemoryItem>();
            Show(0);
            if (memory.gameObject.activeSelf) _ = Load(0);
        }

        void ResetView()
        {
            items = Array.Empty<MemoryItem>();
            Show(0);
            input.text = "";
            subtitle.text = "";
            seen = "";
        }

        async Task Load(int wanted, string value = null, bool confirm = false, bool all = false)
        {
            if (client.Busy || value != null && string.IsNullOrWhiteSpace(value)) return;
            var id = items.Length == 0 ? null : items[index].id;
            prompt.text = "讀取中…";
            var rows = await client.Memories(id, value, confirm, all);
            if (!this || !memory.gameObject.activeSelf) return;
            items = rows ?? Array.Empty<MemoryItem>();
            Show(wanted);
            if (rows == null) prompt.text = client.Error;
        }

        void Confirm(bool all)
        {
            if (client.Busy) return;
            if (confirming && eraseAll == all) _ = Load(0, confirm: true, all: all);
            else
            {
                confirming = true;
                eraseAll = all;
                prompt.text = all ? "再按一次「清空記憶」確認。此操作無法復原。" : "再按一次「刪除這筆」確認。此操作無法復原。";
            }
        }

        void Show(int wanted)
        {
            confirming = false;
            index = Mathf.Clamp(wanted, 0, Math.Max(0, items.Length - 1));
            bool any = items.Length > 0;
            count.text = any ? (index + 1) + " / " + items.Length : "0 / 0";
            back.interactable = index > 0;
            next.interactable = index + 1 < items.Length;
            remove.interactable = any;
            clear.interactable = any;
            edit.text = "";
            bool editable = any && items[index].kind == "preference";
            change.interactable = edit.interactable = editable;
            details.text = "目前沒有記憶";
            prompt.text = editable ? "只更正已知的偏好。原本的錯誤內容不當成往事。" : "已發生的事件可以刪除。";
            if (!any) return;
            var row = items[index];
            details.text = (string.IsNullOrEmpty(row.content) ? row.value : row.content) + "\n" +
                row.source_kind + "    " + row.created_at + "    " + row.status +
                (string.IsNullOrEmpty(row.expires_at) ? "" : "\n有效至 " + row.expires_at);
        }

        void LateUpdate()
        {
            if (!Ready) return;
            string state = client.State switch
            {
                DialogueState.Listening => "聆聽中", DialogueState.Recognizing => "辨識中",
                DialogueState.Review => "請確認", DialogueState.Thinking => "思考中",
                DialogueState.Speaking => "說話中", DialogueState.Acting => "互動中",
                DialogueState.Recovery => "可重試", _ => "待機"
            };
            banner.text = "YINING  /  " + controls.Mode + "   " + client.SpeechLabel + "   " +
                (controls.Notice != "" ? controls.Notice : client.Provider);
            status.text = client.SubtitleOnly ? state + "\n僅字幕" : state;
            subtitle.text = client.Error != "" ? client.Error : client.Subtitle;
            if (client.State == DialogueState.Review && seen != client.Transcript) input.text = client.Transcript;
            seen = client.Transcript;
            send.interactable = input.interactable = !client.Busy && !Modal;
            listen.interactable = !Modal && (!client.Busy || client.State == DialogueState.Listening);
            listenText.text = client.State == DialogueState.Listening ? "結束" :
                client.State == DialogueState.Review ? "重試" : "說話   V";
            var whWorld = client.World;
            bool whReview = client.State == DialogueState.Review && whWorld.HasPendingVoiceContext;
            RoomItem item = whWorld.Find(whReview ? whWorld.VoiceLockedTarget : whWorld.Selected);
            bool whValid = item && item.Available;
            whShownId = whReview && whValid ? item.Id : "";
            target.transform.parent.gameObject.SetActive(whReview || whValid);
            if (whReview)
                target.text = whValid ? "送出確認：" + item.Label : "無有效指向";
            else if (whValid) target.text = "已指向   " + item.Label;
            if (!controls.Hardware) cursor.enabled = controls.Mode == "XR 模擬";
            if (debug && debug.gameObject.activeSelf)
                info.text = $"{client.LastTargetId}   {client.LastActionStatus}    r{client.WorldRevision}   {validation}\n" +
                    $"point_at / inspect / look_at / toggle\n{client.DebugInfo}";
        }

        public void SetHardware(bool active)
        {
            if (!Ready) return;
            if (active)
            {
                canvas.renderMode = RenderMode.WorldSpace;
                canvas.worldCamera = view;
                root.SetParent(view.transform, false);
                root.sizeDelta = new Vector2(1280, 720);
                root.localScale = Vector3.one * .00086f;
                root.SetLocalPositionAndRotation(Vector3.forward * .94f, Quaternion.identity);
            }
            else
            {
                root.SetParent(transform, false);
                canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            }
        }

        // WH/Pointer v1. Keep hover feedback separate from the confirmed selection.
        Text whAimText;
        string whLastAim;

        public void WHAimHint(string label)
        {
            if (!Ready || !root) return;
            if (label == null)
            {
                if (cursor) cursor.enabled = false;
                if (whAimText) whAimText.transform.parent.gameObject.SetActive(false);
                whLastAim = null;
                return;
            }
            if (!whAimText)
            {
                var bar = Panel(root, "WH Aim", 0, -84, 300, 38, Ink, 1);
                bar.GetComponent<Image>().raycastTarget = false;
                whAimText = Label(bar, "", 0, 0, 296, 36, 19, Paper);
            }
            if (whLastAim == label) return;
            whLastAim = label;
            whAimText.transform.parent.gameObject.SetActive(true);
            whAimText.text = "瞄準  " + label;
        }

        public bool PointAtUI(Ray ray, bool click) => PointAtUI(ray, click, out _);

        public bool PointAtUI(Ray ray, bool click, out float distance)
        {
            cursor.enabled = false;
            if (!new Plane(root.forward, root.position).Raycast(ray, out distance)) return false;
            var point = ray.GetPoint(distance);
            for (int i = buttons.Count - 1; i >= 0; i--)
            {
                var button = buttons[i];
                if (!button.isActiveAndEnabled || !button.interactable) continue;
                var rect = (RectTransform)button.transform;
                if (!rect.rect.Contains(rect.InverseTransformPoint(point))) continue;
                cursor.enabled = true;
                cursor.rectTransform.position = point;
                if (click) button.onClick.Invoke();
                return true;
            }
            return false;
        }

        void OnDestroy()
        {
            if (client) client.Cleared -= ResetView;
            if (font) Destroy(font);
        }
    }
}
