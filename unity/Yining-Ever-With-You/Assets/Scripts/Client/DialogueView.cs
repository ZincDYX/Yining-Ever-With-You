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
    public sealed partial class DialogueView : MonoBehaviour
    {
        [SerializeField] YiningClient client;
        [SerializeField] YiningPlayer controls;
        [SerializeField] Camera view;
        Canvas canvas;
        RectTransform root, memory, pause, debug, dateScreen, chat;
        Text chapter, dateTitle, dateCopy, dateNote, dayLabel, dateActionText, secondaryText;
        Button primary, secondary, finish;
        bool endingPrompt, resetting;
        public bool OnCover => dateScreen && dateScreen.gameObject.activeSelf;
        public bool CanAttend => Ready && !BlocksMovement && !client.Busy && input.text.Length == 0 &&
            client.State != DialogueState.Review && (!debug || !debug.gameObject.activeSelf);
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
        bool Modal => OnCover || memory.gameObject.activeSelf || pause.gameObject.activeSelf;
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
            BuildManuscript();
            BuildJournal();
            BuildMenu();
            if (Debug.isDebugBuild) BuildDebug();
            BuildDates();
            client.Cleared += ResetView;
            Ready = true;
            if (Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") < 0) _ = OpenDates();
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
            chat = Rect(root, "Play", 0, 0, 0, 0);
            chat.anchorMin = Vector2.zero;
            chat.anchorMax = Vector2.one;
            var header = Panel(chat, "Mode", -388, -38, 464, 40, Ink, 1);
            banner = Label(header, "", 0, 0, 442, 38, 15, Paper, TextAnchor.MiddleLeft);
            var top = Rect(chat, "Tools", 496, -38, 248, 40, 1);
            finish = Btn(top, "結束今天", -194, 0, 130, Plum, AskEnd);
            dayLabel = Label(Panel(chat, "Visit", -388, -83, 464, 38, Ink, 1), "", 0, 0, 443, 36,
                17, Gold, TextAnchor.MiddleLeft);
            Btn(top, "記憶   F2", -62, 0, 116, Sea, ToggleMemory);
            Btn(top, "選單   Esc", 62, 0, 116, Ink, ToggleMenu);
            var bar = Panel(chat, "Conversation", 0, 74, 1060, 122, Ink, 0);
            Label(bar, "沈以寧", -463, 27, 104, 40, 23, Gold);
            subtitle = Label(bar, "", 0, 28, 788, 58, 20, Paper, TextAnchor.MiddleLeft);
            subtitle.resizeTextForBestFit = true;
            subtitle.resizeTextMinSize = 15;
            subtitle.resizeTextMaxSize = 20;
            status = Label(bar, "", 460, 28, 118, 50, 16, Gold);
            input = Field(bar, "按住 V 說話，放開校對，Enter 送出。按 T 打字。", -156, -29, 714);
            input.onSubmit.AddListener(_ => Submit());
            send = Btn(bar, "送出", 253, -29, 88, Plum, Submit);
            listen = Btn(bar, "說話", 362, -29, 114, Sea, () =>
            {
                if (client.State == DialogueState.Listening) client.EndListening();
                else client.BeginListening();
            });
            listenText = listen.GetComponentInChildren<Text>();
            Btn(bar, "打斷", 471, -29, 84, Plum, client.CancelTurn);
            var selected = Panel(chat, "Selection", 0, -39, 206, 38, Ink, 1);
            selected.GetComponent<Image>().raycastTarget = false;
            target = Label(selected, "", 0, 0, 198, 38, 17, Paper);
            cursor = Label(root, "+", 0, 0, 40, 40, 28, Gold);
        }

        void BuildDates()
        {
            dateScreen = Panel(root, "Anniversary", 0, 0, 0, 0, new Color(.14f, .07f, .12f, .22f));
            dateScreen.anchorMin = Vector2.zero;
            dateScreen.anchorMax = Vector2.one;
            var page = Panel(dateScreen, "Letter", -332, 0, 490, 494, new Color(.15f, .12f, .17f, .96f));
            Panel(page, "Ribbon", -201, 225, 31, 44, Plum);
            Panel(page, "Rule", 0, 87, 401, 1, new Color(1, .83f, .72f, .34f));
            chapter = Label(page, "", 0, 159, 400, 30, 16, Gold, TextAnchor.MiddleLeft);
            dateTitle = Label(page, "", 0, 119, 404, 62, 36, Paper, TextAnchor.MiddleLeft);
            dateCopy = Label(page, "", 0, 17, 402, 131, 21, Paper, TextAnchor.MiddleLeft);
            dateCopy.lineSpacing = 1.18f;
            dateCopy.resizeTextForBestFit = true;
            dateCopy.resizeTextMinSize = 16;
            dateCopy.resizeTextMaxSize = 21;
            dateNote = Label(page, "", 0, -91, 402, 72, 16, Gold, TextAnchor.MiddleLeft);
            primary = Btn(page, "開始約會", -99, -167, 201, Plum, () => _ = Advance());
            secondary = Btn(page, "離開", 115, -167, 171, Sea, Secondary);
            dateActionText = primary.GetComponentInChildren<Text>();
            secondaryText = secondary.GetComponentInChildren<Text>();
            Label(page, "Y I N I N G     /     E V E R   W I T H   Y O U", 0, -219, 403, 26, 12,
                new Color(.84f,.73f,.72f), TextAnchor.MiddleLeft);
            dateScreen.gameObject.SetActive(false);
        }

        void Cover(bool visible)
        {
            dateScreen.gameObject.SetActive(visible);
            chat.gameObject.SetActive(!visible);
            cursor.transform.SetAsLastSibling();
            if (visible && debug) debug.gameObject.SetActive(false);
        }

        public async Task OpenDates()
        {
            endingPrompt = resetting = false;
            Cover(true);
            chapter.text = "01    /    一週年";
            dateTitle.text = "與以寧的約會";
            dateCopy.text = "正在讀取約會手記…";
            dateNote.text = "";
            primary.interactable = secondary.interactable = false;
            bool ok = await client.Calendar();
            if (!this) return;
            primary.interactable = secondary.interactable = true;
            if (ok) ShowDate();
            else
            {
                dateCopy.text = client.Error;
                dateNote.text = "請啟動最新的 Agent 後重試。";
                dateActionText.text = "重新連線";
                secondaryText.text = "離開";
            }
        }

        void ShowDate()
        {
            var date = client.Date;
            bool ended = date.phase == "ended" || date.phase == "finished";
            chapter.text = date.day == 0 ? "PROLOGUE    /    一週年" : $"DATE   {date.day:00}    /    約會手記";
            dateTitle.text = ended ? date.ending : date.day > 0 ? "繼續今天的約會" : "第一次到她家";
            dateCopy.text = date.day == 0 ? date.opening : date.line;
            dateNote.text = ended ? $"聽過 {date.stories} 件物品的故事。進度已保存在本機。" :
                "準星停留或指向桌上的物品，聽她說故事。\n按住 V 說話，放開後確認文字再送出。";
            dateActionText.text = date.phase switch { "new" => "開始約會", "playing" => "繼續約會",
                "ended" => "下一次約會", _ => "重新開始" };
            secondaryText.text = "離開";
        }

        public void AskEnd()
        {
            if (client.Busy || Modal || client.Date?.phase != "playing") return;
            endingPrompt = true;
            Cover(true);
            chapter.text = $"DATE   {client.Date.day:00}    /    道別";
            dateTitle.text = "今天就到這裡？";
            dateCopy.text = "以寧會記得你們一起做過的事，也會帶著今天的感受，和你道別。";
            dateNote.text = "結束後會保存今天的結局。";
            dateActionText.text = "結束今天";
            secondaryText.text = "再待一下";
        }

        public async Task Advance()
        {
            if (client.Busy || !OnCover) return;
            if (client.Date == null || client.Error != "") { await OpenDates(); return; }
            var phase = client.Date.phase;
            if (phase == "finished")
            {
                if (!resetting)
                {
                    resetting = true;
                    dateNote.text = "再按一次將刪除這份存檔、所有記憶與約會進度。";
                    dateActionText.text = "確認重設";
                    secondaryText.text = "取消";
                    return;
                }
                if (await client.ResetProfile(true) && this) await OpenDates();
                return;
            }
            string command = endingPrompt ? "end" : phase == "new" ? "start" : phase == "ended" ? "next" : "";
            if (command != "" && !await client.Calendar(command))
            {
                if (this) { dateNote.text = client.Error; dateActionText.text = "重新讀取"; }
                return;
            }
            if (!this) return;
            endingPrompt = false;
            if (command == "end") ShowDate();
            else Cover(false);
        }

        void Secondary()
        {
            if (client.Busy) return;
            if (endingPrompt) { endingPrompt = false; Cover(false); return; }
            if (resetting) { resetting = false; ShowDate(); return; }
#if UNITY_EDITOR
            UnityEditor.EditorApplication.isPlaying = false;
#else
            Application.Quit();
#endif
        }

        void BuildMenu()
        {
            pause = Panel(root, "Pause", 0, 20, 690, 426, Ink);
            Label(pause, "操作說明", 0, 158, 630, 58, 29, Gold);
            Label(pause, "WASD 移動，右鍵轉向，Home 回到桌前。準星停留聽故事。\n左鍵指物，八秒內說「那個」。F6 切換模擬，空白鍵選取。\n按住 V 再放開，確認辨識文字後送出。按 T 可打字。\n試試「後來呢？」「再講一次」「我們約好下次一起看書」。\nPCVR 右扳機指物、握把說話，左搖桿轉向、左主鍵選單。",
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

        string displayedTarget = "";
        void Submit()
        {
            if (!Modal && client.SubmitReviewed(input.text, displayedTarget))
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
            if (!this) return;
            if (ok) { pause.gameObject.SetActive(false); await OpenDates(); }
            else menuMessage.text = client.Error;
        }

        public void ToggleMenu()
        {
            if (OnCover) { if (endingPrompt || resetting) Secondary(); return; }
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

        public void FocusInput()
        {
            if (client.Ambient) client.CancelTurn();
            if ((!client.Busy || client.Ambient) && !Modal) input.ActivateInputField();
        }

        public void ToggleMemory()
        {
            if (OnCover || client.Busy || pause.gameObject.activeSelf) return;
            if (debug) debug.gameObject.SetActive(false);
            memory.gameObject.SetActive(!memory.gameObject.activeSelf);
            CloseManuscript();
            items = Array.Empty<MemoryItem>();
            Show(0);
            if (memory.gameObject.activeSelf) _ = Load(0);
        }

        void ResetView()
        {
            CloseManuscript();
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
            UpdateAwareness();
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
            if (client.State == DialogueState.Listening && seen != "" && input.text == seen) input.text = "";
            if (client.State == DialogueState.Review && seen != client.Transcript) input.text = client.Transcript;
            seen = client.Transcript;
            input.interactable = (!client.Busy || client.Ambient) && !Modal;
            send.interactable = !client.Busy && !Modal;
            listen.interactable = !Modal && (!client.Busy || client.Ambient || client.State == DialogueState.Speaking || client.State == DialogueState.Listening);
            listenText.text = client.State == DialogueState.Listening ? "結束" :
                client.State == DialogueState.Review ? "重試" : "說話   V";
            var world = client.World;
            bool reviewing = client.State == DialogueState.Review && world.HasPendingVoiceContext;
            RoomItem item = world.Find(reviewing ? world.VoiceLockedTarget : world.Selected);
            bool valid = item && item.Available;
            displayedTarget = reviewing && valid ? item.Id : "";
            target.transform.parent.gameObject.SetActive(valid || (reviewing && world.VoiceTargetLost));
            if (reviewing)
                target.text = valid ? "送出確認：" + item.Label : "物品已失效，僅送文字";
            else if (valid) target.text = "已指向   " + item.Label;
            var date = client.Date;
            finish.interactable = date?.phase == "playing" && !client.Busy && !Modal;
            dayLabel.transform.parent.gameObject.SetActive(date != null);
            if (date != null)
            {
                string feeling = date.mood < .45f ? "低落" : date.mood < .7f ? "有些在意" :
                    date.mood > .88f ? "愉快" : "自在";
                dayLabel.text = $"第 {date.day} 次約會     /     {feeling}     /     聽過 {date.stories} 件物品的故事";
            }
            cursor.text = controls.Attention > 0 ? $"{controls.Attention * 100:0}" : "·";
            if (!controls.Hardware) cursor.enabled = !Modal && date != null;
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
