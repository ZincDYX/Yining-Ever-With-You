using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.UI;
using Motif = Yining.PostcardArt.Motif;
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
        bool endingPrompt;
        internal bool InFinale { get; private set; }
        public bool OnCover => dateScreen && dateScreen.gameObject.activeSelf;
        public bool CanAttend => Ready && !BlocksMovement && !drawer.gameObject.activeSelf &&
            (!client.Busy || client.Observing) && input.text.Length == 0 &&
            client.State != DialogueState.Review && (!debug || !debug.gameObject.activeSelf);
        InputField input, edit;
        WindowsNameInput chatEditor, correctionEditor;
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
        static readonly Color Ink = new Color32(39, 35, 59, 244);
        static readonly Color Plum = new Color32(156, 53, 85, 255);
        static readonly Color Paper = new Color32(255, 249, 239, 255);
        static readonly Color Gold = new Color32(255, 201, 157, 255);
        static readonly Color Sea = new Color32(68, 60, 99, 255);
        static readonly Color Muted = new Color32(99, 81, 96, 255);
        static readonly Color Blush = new Color32(243, 225, 218, 255);
        Sprite round;
        Texture2D corner;
        Font heading;
        PostcardArt reticle;
        RectTransform card, drawer, speechBox, message;
        Text activities, inputHint, sourceKind, stopText;
        RectTransform keyboardHelp, controllerHelp, backdrop, fade;
        Button hovered;
        PointerEventData rayEvent;
        Button stop, menuButton, journalButton;
        bool hardware, latched, previousReview;
        string lastSent = "";
        RectTransform identity;
        InputField nickname;
        readonly Button[] choices = new Button[4];
        static readonly string[] Genders = { "female", "male", "nonbinary", "private" };
        int selectedGender = -1;
        Button addressStyle;
        bool repeatName;

        void RefreshName()
        {
            string name = nickname.text.Trim();
            bool canRepeat = name.Length > 0 && char.IsLetter(name[name.Length - 1]);
            if (!canRepeat) repeatName = false;
            addressStyle.interactable = canRepeat;
            addressStyle.targetGraphic.color = repeatName ? Plum : Sea;
            addressStyle.GetComponentInChildren<Text>().text = repeatName ? "疊字稱呼" : "直接叫我";
            string call = repeatName ? new string(name[name.Length - 1], 2) : name;
            string hint = call.Length == 0 ? "暱稱可留空" : "她會叫你「" + call + "」";
            dateNote.text = hint + "。選擇性別後確認。\n資料會用於模型對話，隨存檔固定。";
        }

        internal bool ChoosingProfile => identity && identity.gameObject.activeSelf;
        public bool TextFocused => Ready && (input.isFocused || chatEditor.Editing || correctionEditor.Editing || nickname.isFocused || nameEditor.Editing || edit.isFocused);

        public bool Ready { get; private set; }
        bool Modal => InFinale || OnCover || memory.gameObject.activeSelf || pause.gameObject.activeSelf;
        public bool BlocksMovement => Ready && (TextFocused || Modal);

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
            }
            var module = EventSystem.current.GetComponent<InputSystemUIInputModule>();
            if (module && !(module.inputOverride is YiningIme))
                module.inputOverride = module.GetComponent<YiningIme>() ?? module.gameObject.AddComponent<YiningIme>();
            font = Font.CreateDynamicFontFromOSFont(new[] { "Microsoft JhengHei UI", "Microsoft YaHei UI",
                "Microsoft JhengHei", "Microsoft YaHei", "Noto Sans CJK TC", "Arial" }, 24);
            heading = Font.CreateDynamicFontFromOSFont(new[] { "PMingLiU", "SimSun", "Microsoft JhengHei" }, 46);
            MakeCorners();
            var node = new GameObject("Dialogue", typeof(RectTransform), typeof(Canvas),
                typeof(CanvasScaler), typeof(GraphicRaycaster));
            root = node.GetComponent<RectTransform>();
            root.SetParent(transform, false);
            canvas = node.GetComponent<Canvas>();
            canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = node.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(1280, 720);
            scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.Expand;
            BuildChat();
            BuildManuscript();
            backdrop = Panel(root, "Dim", 0, 0, 0, 0, new Color(.07f, .04f, .13f, .42f));
            backdrop.anchorMin = Vector2.zero;
            backdrop.anchorMax = Vector2.one;
            backdrop.gameObject.SetActive(false);
            BuildJournal();
            BuildMenu();
            if (Debug.isDebugBuild) BuildDebug();
            BuildDates();
            client.Cleared += ResetView;
            Ready = true;
            if (client.Date != null) _ = EnterSelection();
            else if (Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") < 0) _ = OpenDates();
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

        // One anti-aliased, nine-sliced corner for the whole interface.
        void MakeCorners()
        {
            corner = new Texture2D(64, 64, TextureFormat.RGBA32, false) { wrapMode = TextureWrapMode.Clamp };
            for (int y = 0; y < 64; y++)
                for (int x = 0; x < 64; x++)
                {
                    float dx = Mathf.Max(0, Mathf.Abs(x - 31.5f) - 10);
                    float dy = Mathf.Max(0, Mathf.Abs(y - 31.5f) - 10);
                    corner.SetPixel(x, y, new Color(1,1,1,Mathf.Clamp01(22.1f - Mathf.Sqrt(dx*dx + dy*dy))));
                }
            corner.Apply(false, true);
            round = Sprite.Create(corner, new Rect(0,0,64,64), Vector2.one * .5f, 100, 0,
                SpriteMeshType.FullRect, new Vector4(23,23,23,23));
        }

        PostcardArt Art(Transform parent, Motif type, float x, float y, Color color, float w = 32, float h = 32)
        {
            var art = Rect(parent, type.ToString(), x, y, w, h).gameObject.AddComponent<PostcardArt>();
            art.raycastTarget = false;
            art.Paint(type, color);
            return art;
        }

        RectTransform Panel(Transform parent, string name, float x, float y, float w, float h,
            Color color, float anchor = .5f)
        {
            var t = Rect(parent, name, x, y, w, h, anchor);
            var image = t.gameObject.AddComponent<Image>();
            image.color = color;
            if (w > 34 && h > 28)
            {
                image.sprite = round;
                image.type = Image.Type.Sliced;
                image.pixelsPerUnitMultiplier = h > 90 ? 1.35f : 1.12f;
            }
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
            var t = Panel(parent, title, x, y, w, 46, background);
            var button = t.gameObject.AddComponent<Button>();
            button.targetGraphic = t.GetComponent<Image>();
            button.navigation = new Navigation { mode = Navigation.Mode.None };
            var palette = button.colors;
            palette.normalColor = Color.white;
            palette.highlightedColor = new Color(1, .85f, .79f);
            palette.pressedColor = new Color(.8f,.68f,.73f);
            palette.disabledColor = new Color(.82f,.82f,.88f,.45f);
            palette.fadeDuration = .1f;
            button.colors = palette;
            Label(t, title, 0, 0, w - 8, 40, 18, background == Blush ? Ink : Paper);
            button.onClick.AddListener(() => run());
            buttons.Add(button);
            return button;
        }

        InputField Field(Transform parent, string hint, float x, float y, int width)
        {
            var box = Panel(parent, "Text entry", x, y, width, 46, Paper);
            var field = box.gameObject.AddComponent<YiningTextField>();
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
            fade = Art(chat, Motif.Shade, 0, 134, new Color(.075f,.06f,.14f,.63f), 0, 268).rectTransform;
            fade.anchorMin = Vector2.zero;
            fade.anchorMax = Vector2.right;

            var visit = Panel(chat, "Visit", -514, -46, 196, 46, Ink, 1);
            visit.GetComponent<Image>().raycastTarget = false;
            Art(visit, Motif.Star, -72, 0, Gold);
            dayLabel = Label(visit, "", 12, 1, 151, 40, 18, Paper);
            banner = Label(Rect(chat, "Notice", -406, -103, 400, 40, 1), "", 0, 0, 400, 38, 17, Paper);
            var top = Rect(chat, "Tools", 399, -46, 426, 46, 1);
            activities = Btn(top, "一起做點什麼", -129, 0, 163, Plum, ToggleDrawer).GetComponentInChildren<Text>();
            journalButton = Btn(top, "手記", 28, 0, 122, Ink, ToggleMemory);
            menuButton = Btn(top, "選單", 158, 0, 115, Ink, ToggleMenu);
            Icon(journalButton, Motif.Book);
            Icon(menuButton, Motif.Menu);
            drawer = Panel(chat, "Together", 435, -195, 356, 222, Paper, 1);
            Label(drawer, "今天想做什麼？", -40, 77, 216, 36, 20, Plum, TextAnchor.MiddleLeft);
            finish = Btn(drawer, "結束今天", 0, -76, 306, Plum, () => { HideDrawer(); AskEnd(); });
            drawer.gameObject.SetActive(false);

            speechBox = Panel(chat, "Conversation", 0, 145, 890, 92, Ink, 0);
            speechBox.GetComponent<Image>().raycastTarget = false;
            Art(speechBox, Motif.Star, -411, 17, Gold);
            Label(speechBox, "以寧", -365, 18, 66, 36, 23, Gold);
            status = Label(speechBox, "", -379, -17, 127, 32, 15, Paper);
            Panel(speechBox, "Rule", -307, 0, 1, 52, new Color(1, .83f, .76f, .35f)).GetComponent<Image>().raycastTarget = false;
            subtitle = Label(speechBox, "", 57, 0, 690, 82, 23, Paper, TextAnchor.MiddleLeft);
            subtitle.resizeTextForBestFit = true;
            subtitle.resizeTextMinSize = 17;
            subtitle.resizeTextMaxSize = 23;
            var bar = Rect(chat, "Voice", 0, 56, 884, 60, 0);
            input = Field(bar, "", -73, 0, 432);
            chatEditor = input.gameObject.AddComponent<WindowsNameInput>();
            inputHint = (Text)input.placeholder;
            input.onSubmit.AddListener(_ => Submit());
            send = Btn(bar, "送出", 201, 0, 96, Sea, Submit);
            listen = Btn(bar, "說話", -367, 0, 143, Plum, () =>
            {
                if (client.State == DialogueState.Listening) client.EndListening();
                else client.BeginListening();
            });
            Icon(listen, Motif.Voice);
            listenText = listen.GetComponentInChildren<Text>();
            stop = Btn(bar, "打斷", 314, 0, 108, Ink, () =>
            {
                if (client.ReplayVoice()) return;
                if (client.State == DialogueState.Review) input.text = "";
                client.CancelTurn();
            });
            stopText = stop.GetComponentInChildren<Text>();
            message = Rect(bar, "Compose", -47, 0, 1, 1);
            input.transform.SetParent(message, false);
            send.transform.SetParent(message, false);
            listen.transform.SetParent(message, false);
            stop.transform.SetParent(message, false);
            message.anchoredPosition = new Vector2(94,0);
            var selected = Panel(chat, "Selection", 0, -48, 294, 44, Ink, 1);
            selected.GetComponent<Image>().raycastTarget = false;
            target = Label(selected, "", 0, 0, 273, 40, 18, Paper);
            cursor = Label(root, "", 0, 0, 40, 40, 28, Gold);
            reticle = Art(cursor.transform, Motif.Aim, 0, 0, Paper);
        }

        void Icon(Button button, Motif icon)
        {
            var text = button.GetComponentInChildren<Text>();
            text.rectTransform.anchoredPosition = new Vector2(14, 0);
            text.rectTransform.sizeDelta -= new Vector2(30, 0);
            Art(button.transform, icon, -((RectTransform)button.transform).rect.width/2+27, 0, Gold);
        }

        void ToggleDrawer()
        {
            if (Modal) return;
            bool show = !drawer.gameObject.activeSelf;
            if (show) CloseManuscript();
            drawer.gameObject.SetActive(show);
            activities.text = show ? "收起" : "一起做點什麼";
        }

        void HideDrawer()
        {
            if (drawer && drawer.gameObject.activeSelf) ToggleDrawer();
        }

        void BuildDates()
        {
            dateScreen = Panel(root, "Anniversary", 0, 0, 0, 0, new Color(.14f,.09f,.22f,.12f));
            dateScreen.anchorMin = Vector2.zero;
            dateScreen.anchorMax = Vector2.one;
            card = Rect(dateScreen, "Letter", -325, 0, 522, 582);
            Panel(card, "Shadow", 5, -9, 530, 588, new Color(.12f,.07f,.22f,.32f));
            Panel(card, "Stationery", 0, 0, 522, 582, Paper);
            Art(card, Motif.Skyline, 0, 202, Color.white, 464, 122);
            var tape = Panel(card, "Tape", 0, 282, 133, 30, new Color(.92f,.64f,.52f,.79f));
            tape.localRotation = Quaternion.Euler(0,0,-4);
            for (int i=-3;i<=3;i++) Art(tape, Motif.Star, i*17, 0, new Color(1,.96f,.84f,.68f)).rectTransform.localScale = Vector3.one*.39f;
            chapter = Label(card, "", -36, 113, 384, 32, 16, Plum, TextAnchor.MiddleLeft);
            Art(card, Motif.Star, 220, 112, Plum);
            dateTitle = Label(card, "", 0, 67, 454, 68, 42, Ink, TextAnchor.MiddleLeft);
            dateTitle.font = heading;
            dateTitle.fontStyle = FontStyle.Bold;
            dateTitle.resizeTextForBestFit = true;
            dateTitle.resizeTextMinSize = 25;
            dateTitle.resizeTextMaxSize = 42;
            Panel(card, "Line", 0, 30, 451, 1, new Color(.56f,.25f,.28f,.35f));
            dateCopy = Label(card, "", 0, -32, 451, 128, 20, Ink, TextAnchor.MiddleLeft);
            dateCopy.lineSpacing = 1.04f;
            dateCopy.resizeTextForBestFit = true;
            dateCopy.resizeTextMinSize = 16;
            dateCopy.resizeTextMaxSize = 20;
            dateNote = Label(card, "", 0, -125, 450, 68, 17, Muted, TextAnchor.MiddleLeft);
            identity = Rect(card, "Player", 0, 0, 470, 240);
            nickname = Field(identity, "名字或暱稱（選填）", -110, -4, 230);
            nameEditor = nickname.gameObject.AddComponent<WindowsNameInput>();
            Btn(identity, "貼上", 50, -4, 68, Blush, PasteName);
            addressStyle = Btn(identity, "直接叫我", 160, -4, 130, Sea, () =>
            {
                repeatName = !repeatName;
                RefreshName();
            });
            nickname.onValueChanged.AddListener(_ => RefreshName());
            nickname.characterLimit = 16;
            nickname.targetGraphic.color = new Color32(245, 230, 226, 255);
            string[] labels = { "女", "男", "非二元", "不透露" };
            for (int i = 0; i < choices.Length; i++)
            {
                int index = i;
                choices[i] = Btn(identity, labels[i], -171 + i * 114, -65, 106, Blush, () => ChooseGender(index));
            }
            identity.gameObject.SetActive(false);
            primary = Btn(card, "開始約會", -78, -201, 292, Plum, () => _ = Advance());
            secondary = Btn(card, "離開", 157, -201, 136, Blush, Secondary);
            primary.GetComponent<RectTransform>().sizeDelta = new Vector2(292,56);
            secondary.GetComponent<RectTransform>().sizeDelta = new Vector2(136,56);
            Art(primary.transform, Motif.Arrow, 111, 0, Paper);
            dateActionText = primary.GetComponentInChildren<Text>();
            dateActionText.fontSize = 21;
            secondaryText = secondary.GetComponentInChildren<Text>();
            Label(card, "Y I N I N G       /       E V E R   W I T H   Y O U", 0,-258,452,26,13,Muted);
            BuildSaves();
            dateScreen.gameObject.SetActive(false);
        }

        internal void ChooseGender(int index)
        {
            if (client.Busy) return;
            selectedGender = index;
            for (int i = 0; i < choices.Length; i++)
            {
                choices[i].targetGraphic.color = i == index ? Plum : Blush;
                choices[i].GetComponentInChildren<Text>().color = i == index ? Paper : Ink;
            }
            primary.interactable = index >= 0;
        }

        void ProfileStep(bool show)
        {
            SaveActions(false);
            identity.gameObject.SetActive(show);
            dateCopy.gameObject.SetActive(!show);
            primary.interactable = true;
            if (!show) return;
            chapter.text = "我的存檔     /     玩家資料";
            dateTitle.text = "以寧怎麼稱呼你？";
            RefreshName();
            dateActionText.text = creating || client.Date.day == 0 ? "確認並開始" : "確認並繼續";
            secondaryText.text = "返回";
            ChooseGender(selectedGender);
        }

        void Cover(bool visible)
        {
            HideDrawer();
            dateScreen.gameObject.SetActive(visible);
            chat.gameObject.SetActive(!visible);
            cursor.transform.SetAsLastSibling();
            if (visible && debug) debug.gameObject.SetActive(false);
        }

        public async Task OpenDates()
        {
            endingPrompt = creating = fromPause = repeatName = false;
            selectedGender = -1;
            nickname.text = "";
            ProfileStep(false);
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
            SaveActions(true);
            var date = client.Date;
            bool ended = date.phase == "ended" || date.phase == "finished";
            chapter.text = date.day == 0 ? "序章     /     在一起一週年" : $"約會手記     /     第 {date.day:00} 次";
            if (!string.IsNullOrEmpty(date.display_name)) chapter.text = date.display_name + "   /   " + $"第 {date.day:00} 次約會";
            dateTitle.text = ended ? date.ending : date.day > 0 ? "繼續今天的約會" : "第一次到她家";
            dateCopy.text = date.day == 0 ? date.opening : date.line;
            if (!ended && string.IsNullOrWhiteSpace(dateCopy.text)) dateCopy.text = "今天想從哪裡聊起？";
            dateActionText.text = date.phase switch { "new" => "新遊戲", "playing" => "繼續約會",
                "ended" => "下一次約會", _ => "新遊戲" };
            secondaryText.text = "離開";
        }

        public void AskEnd()
        {
            client.InterruptObservation();
            if (client.Busy || Modal || client.Date?.phase != "playing") return;
            SaveActions(false);
            endingPrompt = true;
            Cover(true);
            chapter.text = $"DATE   {client.Date.day:00}    /    道別";
            dateTitle.text = "今天就到這裡？";
            dateCopy.text = "以寧會記得你們一起做過的事，也會帶著今天的感受，和你道別。";
            dateNote.text = "結束後會保存今天的結局。部分結局含突發驚嚇與持刀畫面。";
            dateActionText.text = "結束今天";
            secondaryText.text = "再待一下";
        }

        public async Task Advance()
        {
            if (client.Busy || !OnCover || Browsing) return;
            if (client.Date == null || (!creating && !endingPrompt && client.Error != "")) { await OpenDates(); return; }
            if (!creating && client.Date.phase == "finished") { BeginNew(); return; }
            var phase = creating ? "new" : client.Date.phase;
            string command = endingPrompt ? "end" : phase == "new" ? "start" : phase == "ended" ? "next" : "";
            string name = "", gender = "", style = "name";
            if (!endingPrompt && (creating || string.IsNullOrEmpty(client.Date.gender)))
            {
                if (!ChoosingProfile) { ProfileStep(true); return; }
                if (selectedGender < 0) return;
                nameEditor.Finish();
                name = nickname.text.Trim().Normalize();
                if (name.Length > 0 && (!System.Text.RegularExpressions.Regex.IsMatch(name, @"^[\p{L}\p{M}\p{N}·・' -]+$") ||
                    !System.Text.RegularExpressions.Regex.IsMatch(name, @"[\p{L}\p{N}]")))
                {
                    dateNote.text = "請用文字或數字填寫暱稱，或留空。";
                    return;
                }
                gender = Genders[selectedGender];
                style = repeatName ? "repeat" : "name";
                if (creating)
                {
                    await SelectSave(null, name, gender, style);
                    return;
                }
                if (phase != "new")
                {
                    if (!await client.Calendar("identify", name, gender, style))
                    {
                        if (this) dateNote.text = client.Error;
                        return;
                    }
                    name = gender = "";
                    style = "name";
                }
            }
            if (command != "" && !await client.Calendar(command, name, gender, style))
            {
                if (this) { dateNote.text = client.Error; dateActionText.text = "重新讀取"; }
                return;
            }
            if (!this) return;
            ProfileStep(false);
            endingPrompt = false;
            if (command == "") client.Room?.ResumeVisit(client.Date.day);
            if (command == "end" && client.Date.cinematic)
                StartCoroutine(PlayFinale());
            else if (command == "end") ShowDate();
            else Cover(false);
        }

        System.Collections.IEnumerator PlayFinale()
        {
            InFinale = true;
            dateScreen.gameObject.SetActive(false);
            chat.gameObject.SetActive(false);
            cursor.gameObject.SetActive(false);
            try
            {
                yield return BedroomFinale.Play(view, controls, client.Character);
            }
            finally
            {
                InFinale = false;
                if (this && cursor)
                {
                    cursor.gameObject.SetActive(true);
                    Cover(true);
                    ShowDate();
                    if (hardware) SetPanelPose();
                }
            }
        }

        void Secondary()
        {
            if (client.Busy) return;
            if (Browsing || ChoosingProfile) { LeaveSelection(); return; }
            if (endingPrompt) { endingPrompt = false; Cover(false); return; }
#if UNITY_EDITOR
            UnityEditor.EditorApplication.isPlaying = false;
#else
            Application.Quit();
#endif
        }

        void BuildMenu()
        {
            pause = Panel(root, "Pause", 0, 0, 720, 470, Paper);
            Art(pause, Motif.Cat, 300, 184, Ink);
            Label(pause, "稍微歇一下", -74, 180, 480, 57, 32, Ink, TextAnchor.MiddleLeft).font = heading;
            Panel(pause, "Rule", 0, 143, 628, 1, Blush);
            keyboardHelp = Rect(pause, "Keys", 0, 43, 628, 172);
            HelpRow(keyboardHelp, -166, 65, "WASD", "移動　右鍵轉向");
            HelpRow(keyboardHelp, -166, 22, "V", "按住說話，放開核對");
            HelpRow(keyboardHelp, -166, -21, "T", "打字　Enter 送出");
            HelpRow(keyboardHelp, -166, -64, "Esc", "返回或中止對話");
            HelpRow(keyboardHelp, 164, 65, "B / C", "坐床邊或書桌椅");
            HelpRow(keyboardHelp, 164, 22, "E / F", "站起來或一起走");
            HelpRow(keyboardHelp, 164, -21, "M / F2", "翻畫稿或讀手記");
            HelpRow(keyboardHelp, 164, -64, "左鍵", "拿起、遞給她或放回");
            controllerHelp = Rect(pause, "Controllers", 0, 43, 628, 172);
            HelpRow(controllerHelp, -166, 65, "右扳機", "指向物品或選擇按鈕", true);
            HelpRow(controllerHelp, -166, 22, "右握把", "按住說話，放開後用扳機送出或重錄", true);
            HelpRow(controllerHelp, -166, -21, "左搖桿", "往前後左右移動，按下坐下或起身", true);
            HelpRow(controllerHelp, -166, -64, "右搖桿", "左右撥動轉 30°　左主鍵 X 開關選單", true);
            Btn(pause, "繼續約會", -240, -94, 148, Plum, ToggleMenu);
            Btn(pause, "翻開手記", -80, -94, 148, Sea, () => { ToggleMenu(); ToggleMemory(); });
            Btn(pause, "重設存檔", 80, -94, 148, Blush, () => _ = ResetSave());
            Btn(pause, "離開遊戲", 240, -94, 148, Blush, () =>
            {
                client.CancelTurn();
#if UNITY_EDITOR
                UnityEditor.EditorApplication.isPlaying = false;
#else
                Application.Quit();
#endif
            });
            Btn(pause, "新遊戲", -160, -150, 308, Sea, BeginNew);
            Btn(pause, "讀取存檔", 160, -150, 308, Sea, () => _ = Browse());
            menuMessage = Label(pause, "", 0, -202, 626, 50, 16, Muted, TextAnchor.MiddleCenter);
            pause.gameObject.SetActive(false);
        }

        void HelpRow(RectTransform parent, float x, float y, string key, string use, bool wide = false)
        {
            var cap = Panel(parent, key, x - 103, y, 82, 34, Blush);
            Label(cap, key, 0, 0, 80, 32, 17, Plum);
            Label(parent, use, x + (wide ? 221 : 49), y, wide ? 540 : 196, 40, 18, Ink, TextAnchor.MiddleLeft);
        }

        void ShowControls()
        {
            keyboardHelp.gameObject.SetActive(!hardware);
            controllerHelp.gameObject.SetActive(hardware);
        }

        void BuildJournal()
        {
            memory = Panel(root, "Memories", 0, 0, 776, 490, Paper);
            Art(memory, Motif.Book, -327, 192, Plum);
            Label(memory, "我們的手記", -191, 192, 207, 52, 30, Ink, TextAnchor.MiddleLeft).font = heading;
            count = Label(memory, "", -22, 192, 130, 40, 17, Muted);
            Btn(memory, "合上", 282, 192, 122, Sea, ToggleMemory);
            journalPage = Rect(memory, "Entries", 0, 0, 760, 480);
            BuildMindPage();
            var sheet = Panel(journalPage, "Entry", 0, 64, 690, 144, Blush);
            sourceKind = Label(sheet, "", 0, 44, 640, 38, 17, Plum, TextAnchor.MiddleLeft);
            details = Label(sheet, "", 0, -16, 640, 85, 21, Ink, TextAnchor.MiddleLeft);
            details.resizeTextForBestFit = true;
            details.resizeTextMinSize = 16;
            details.resizeTextMaxSize = 21;
            var correction = Rect(journalPage, "Correction", -89, -54, 514, 50);
            Btn(correction, "上個", -207, 0, 98, Sea, () => PickChoice(-1));
            Btn(correction, "下個", 207, 0, 98, Sea, () => PickChoice(1));
            edit = Field(correction, "輸入正確的偏好", 0, 0, 292);
            correctionEditor = edit.gameObject.AddComponent<WindowsNameInput>();
            edit.GetComponent<Image>().color = Blush;
            edit.textComponent.alignment = TextAnchor.MiddleCenter;
            edit.onValueChanged.AddListener(value => change.interactable = items.Length > 0 &&
                !string.IsNullOrWhiteSpace(value) && value.Trim() != items[index].value);
            change = Btn(journalPage, "更正偏好", 266, -54, 156, Plum, () => _ = Load(index, value: edit.text));
            back = Btn(journalPage, "上一筆", -267, -123, 154, Sea, () => Show(index - 1));
            next = Btn(journalPage, "下一筆", -99, -123, 154, Sea, () => Show(index + 1));
            remove = Btn(journalPage, "刪除這筆", 99, -123, 154, Blush, () => Confirm(false));
            clear = Btn(journalPage, "清空記憶", 267, -123, 154, Blush, () => Confirm(true));
            prompt = Label(journalPage, "", 0, -191, 682, 65, 17, Muted, TextAnchor.MiddleLeft);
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
            chatEditor.Finish();
            string submitted = input.text;
            if (!Modal && client.SubmitReviewed(submitted, displayedTarget))
            {
                lastSent = submitted;
                seen = "";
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
            if (InFinale) return;
            if (OnCover) { if (endingPrompt || Browsing || ChoosingProfile) Secondary(); return; }
            if (memory.gameObject.activeSelf) { ToggleMemory(); return; }
            if (debug) debug.gameObject.SetActive(false);
            if (client.Busy) client.CancelTurn();
            HideDrawer();
            CloseManuscript();
            resetPending = false;
            ShowControls();
            menuMessage.text = hardware ? "A 拿取或放回　左扳機遞給她　B 復位　Y 邀她走動" :
                "注視聽介紹。點書或飲料拿起，走近點以寧遞給她，點別處放回。";
            if (controls.Notice != "") menuMessage.text += "\n" + controls.Notice;
            pause.gameObject.SetActive(!pause.gameObject.activeSelf);
        }

        public void ToggleDebug()
        {
            if (debug && !Modal) debug.gameObject.SetActive(!debug.gameObject.activeSelf);
        }

        public void FocusInput()
        {
            if (client.Ambient) client.CancelTurn();
            if ((!client.Busy || client.Ambient) && !Modal)
            {
                if (!hardware)
                {
                    chatEditor.Begin();
                    if (chatEditor.Editing) return;
                }
                EventSystem.current?.SetSelectedGameObject(input.gameObject);
                input.ActivateInputField();
            }
        }

        public void ToggleMemory()
        {
            client.InterruptObservation();
            if (OnCover || client.Busy || pause.gameObject.activeSelf) return;
            if (debug) debug.gameObject.SetActive(false);
            HideDrawer();
            ShowMind(false);
            memory.gameObject.SetActive(!memory.gameObject.activeSelf);
            CloseManuscript();
            items = Array.Empty<MemoryItem>();
            Show(0);
            if (memory.gameObject.activeSelf) _ = Load(0);
        }

        void ResetView()
        {
            ResetMind();
            CloseManuscript();
            ResetAttention();
            items = Array.Empty<MemoryItem>();
            Show(0);
            input.text = "";
            subtitle.text = "";
            lastSent = seen = "";
        }

        async Task Load(int wanted, string value = null, bool confirm = false, bool all = false)
        {
            if (client.Busy || value != null && string.IsNullOrWhiteSpace(value)) return;
            var id = items.Length == 0 ? null : items[index].id;
            prompt.text = "讀取中…";
            var rows = await client.Memories(id, value, confirm, all);
            if (!this || !memory.gameObject.activeSelf) return;
            if (rows != null)
                items = Array.FindAll(rows, row => row.kind != "reflection" && row.source_kind != "date");
            else if (value != null && items.Length > 0)
            {
                prompt.text = client.Error;
                return;
            }
            else items = Array.Empty<MemoryItem>();
            Show(wanted);
            if (rows == null) prompt.text = client.Error;
            else if (value != null) prompt.text = "已更正。下次見面也會記得。";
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

        void PickChoice(int step)
        {
            if (client.Busy || items.Length == 0) return;
            var row = items[index];
            if (row.choices == null || row.choices.Length == 0) return;
            int current = Array.IndexOf(row.choices, edit.text);
            if (current < 0) current = Array.IndexOf(row.choices, row.value);
            edit.text = row.choices[(Math.Max(0, current) + step + row.choices.Length) % row.choices.Length];
            confirming = false;
            prompt.text = "選好後按「更正偏好」。以後就照新的喜好。";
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
            edit.interactable = editable;
            if (editable) edit.text = items[index].value;
            change.interactable = false;
            edit.transform.parent.gameObject.SetActive(editable);
            change.gameObject.SetActive(editable);
            sourceKind.text = "還沒有寫下來的事";
            details.text = "聊聊喜歡的東西，或一起看看房裡的物品吧。";
            prompt.text = !any ? "" : editable ? "更正後以新偏好為準，原本的錯誤不會被當成往事。" :
                "可以移除這筆內容。清空記憶會一併移除其他記錄。";
            if (!any) return;
            var row = items[index];
            string category = row.kind switch
            {
                "preference" => "你說的喜好", "episode" => "一起做過的事",
                "hypothesis" => "還不確定", "relationship" => "相處片段",
                "note" when row.source_kind == "reported_statement" => "你提過的人",
                _ => "你說過的事"
            };
            string stamp = DateTimeOffset.TryParse(row.created_at, out var time) ?
                time.ToLocalTime().ToString("yyyy / MM / dd    HH:mm") : "";
            sourceKind.text = category + "     " + stamp;
            if (DateTimeOffset.TryParse(row.expires_at, out var expiry))
                sourceKind.text += "     有效至 " + expiry.ToLocalTime().ToString("MM/dd HH:mm");
            details.text = editable ? "你喜歡的是「" + row.value + "」。" :
                string.IsNullOrEmpty(row.content) ? row.value : row.content;
        }

        void LateUpdate()
        {
            if (!Ready || InFinale) return;
            UpdateMind();
            chat.gameObject.SetActive(!Modal);
            backdrop.gameObject.SetActive(!hardware && (memory.gameObject.activeSelf || pause.gameObject.activeSelf));
            UpdateAwareness();
            bool observing = client.Observing;
            string state = client.State switch
            {
                DialogueState.Listening => "聆聽中", DialogueState.Recognizing => "辨識中",
                DialogueState.Review => "請確認", DialogueState.Thinking when !observing => "思考中",
                DialogueState.Speaking => "說話中", DialogueState.Acting => "互動中",
                DialogueState.Recovery => "可重試", _ => "待機"
            };
            banner.text = client.Error != "" ? client.Error : controls.Notice;
            bool review = client.State == DialogueState.Review;
            bool failed = client.State == DialogueState.Recovery;
            if (failed && lastSent != "" && input.text.Length == 0)
            {
                input.text = lastSent;
                lastSent = "";
            }
            if (!client.Busy && !failed && !review) lastSent = "";
            inputHint.text = hardware ? "左搖桿走　右搖桿轉　右握把說話　X 說明" : "V 說話   ·   T 打字   ·   F4 換麥克風";
            if (review && previousReview && !TextFocused && !Modal && Keyboard.current?.enterKey.wasPressedThisFrame == true)
                Submit();
            previousReview = review;
            bool replay = client.CanReplayVoice;
            stop.gameObject.SetActive((client.Busy && !observing) || review || replay);
            stopText.text = replay ? "重播" : review ? "取消" : "打斷";
            message.anchoredPosition = new Vector2(stop.gameObject.activeSelf ? 35 : 94, 0);
            speechBox.gameObject.SetActive(review || (client.Busy && !observing) || (!failed && client.Subtitle != ""));
            if (hardware && Modal != latched) SetPanelPose();
            reticle.enabled = cursor.enabled;
            reticle.Paint(Motif.Aim, Paper, hardware ? (hovered ? 1 : 0) : controls.Attention);
            status.text = client.VoiceUnavailable ? "語音暫時無法播放" :
                client.SubtitleOnly ? "僅字幕" : state;
            subtitle.text = client.State switch
            {
                DialogueState.Listening => hardware ? "正在聽，說完鬆開握把。" : client.MicStatus,
                DialogueState.Recognizing => "正在辨識剛才的話…",
                DialogueState.Review => "看看下方的文字。沒問題就送出，也可以重錄。",
                DialogueState.Thinking when !observing => "…",
                _ => client.Subtitle
            };
            string heard = review ? client.Transcript : client.PartialTranscript;
            if (!string.IsNullOrEmpty(seen) && heard == "" && input.text == seen) input.text = "";
            if (!string.IsNullOrEmpty(heard) && heard != seen) input.text = heard;
            seen = heard;
            input.interactable = (!client.Busy || client.Ambient) && !Modal;
            send.interactable = (!client.Busy || observing) && !Modal && !string.IsNullOrWhiteSpace(input.text);
            listen.interactable = !Modal && (!client.Busy || client.Ambient || client.State == DialogueState.Speaking || client.State == DialogueState.Listening);
            listenText.text = client.State == DialogueState.Listening ? "結束" :
                client.State == DialogueState.Review ? "重錄" : hardware ? "說話" : "說話   V";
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
            finish.interactable = date?.phase == "playing" && (!client.Busy || observing) && !Modal;
            dayLabel.transform.parent.gameObject.SetActive(date != null);
            if (date != null) dayLabel.text = $"第 {date.day:00} 次約會";
            if (!hardware)
            {
                cursor.enabled = !Modal && !Reading && date != null;
                reticle.enabled = cursor.enabled;
            }
            if (debug && debug.gameObject.activeSelf)
                info.text = $"{controls.Mode}  {client.SpeechLabel}  {client.Provider}\n{client.LastTargetId}   {client.LastActionStatus}    r{client.WorldRevision}   {validation}\n" +
                    $"point_at / inspect / look_at / toggle\n{client.DebugInfo}";
        }

        public void SetHardware(bool active)
        {
            if (!Ready) return;
            hardware = active;
            // Desktop dimming covers a screen. In the headset it would be a
            // conspicuous floating rectangle extending beyond the actual page.
            dateScreen.GetComponent<Image>().enabled = !active;
            fade.gameObject.SetActive(!active);
            ShowControls();
            Hover(null);
            if (active)
            {
                canvas.renderMode = RenderMode.WorldSpace;
                canvas.worldCamera = view;
                root.sizeDelta = new Vector2(1280, 720);
                SetPanelPose();
            }
            else
            {
                latched = false;
                root.SetParent(transform, false);
                root.localScale = Vector3.one;
                root.localRotation = Quaternion.identity;
                canvas.renderMode = RenderMode.ScreenSpaceOverlay;
            }
            card.anchoredPosition = new Vector2(active ? 0 : -325, 0);
            comicTitle.text = active ? "翻畫稿" : "翻畫稿   M";
        }

        void SetPanelPose()
        {
            // Freeze a modal in the room so turning one's head can scan the
            // page. The small in-game HUD continues to follow the headset.
            latched = Modal;
            root.SetParent(view.transform, false);
            root.localScale = Vector3.one * .00118f;
            root.SetLocalPositionAndRotation(Vector3.forward * 1.25f, Quaternion.identity);
            if (latched) root.SetParent(transform, true);
        }

        // WH/Pointer v1. Keep hover feedback separate from the confirmed selection.
        Text whAimText;
        string whLastAim;

        public void WHAimHint(string label)
        {
            if (!Ready || !root) return;
            if (label == null || label == "未瞄準物品" || label == "介面" || Modal)
            {
                if (cursor && label == null)
                {
                    cursor.enabled = false;
                    Hover(null);
                }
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
            whAimText.text = label;
        }

        public bool PointAtUI(Ray ray, bool click) => PointAtUI(ray, click, out _);

        public bool PointAtUI(Ray ray, bool click, out float distance)
        {
            cursor.enabled = false;
            if (!new Plane(root.forward, root.position).Raycast(ray, out distance))
            {
                Hover(null);
                return false;
            }
            var point = ray.GetPoint(distance);
            for (int i = buttons.Count - 1; i >= 0; i--)
            {
                var button = buttons[i];
                if (!button.isActiveAndEnabled || !button.interactable) continue;
                if (Modal && !button.transform.IsChildOf(OnCover ? dateScreen :
                    memory.gameObject.activeSelf ? memory : pause)) continue;
                var rect = (RectTransform)button.transform;
                if (!rect.rect.Contains(rect.InverseTransformPoint(point))) continue;
                cursor.enabled = true;
                cursor.rectTransform.position = point;
                Hover(button);
                if (click) button.onClick.Invoke();
                return true;
            }
            Hover(null);
            return false;
        }

        void Hover(Button button)
        {
            if (hovered == button || !EventSystem.current) return;
            rayEvent ??= new PointerEventData(EventSystem.current);
            if (hovered) hovered.OnPointerExit(rayEvent);
            hovered = button;
            if (hovered) hovered.OnPointerEnter(rayEvent);
        }

        void OnDestroy()
        {
            if (client) client.Cleared -= ResetView;
            if (font) Destroy(font);
            if (heading) Destroy(heading);
            if (round) Destroy(round);
            if (corner) Destroy(corner);
        }
    }
}
