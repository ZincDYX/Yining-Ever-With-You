using System;
using UnityEngine;
using UnityEngine.UI;
using UnityEngine.InputSystem;

namespace Yining
{
    public sealed partial class DialogueView
    {
        RectTransform manuscript;
        Button comicButton, previousPage, nextPage;
        Text pageLabel, caption, comicTitle;
        ComicPanel inkPanel, paperCopy;
        string lastEdition;
        float activeAt, nextThought, gazeStarted, oldDistance, motion, sampled;
        int page, flips, revisits, lastDay, quietChecks;
        float lastCheck;
        string consideredFocus;
        int consideredPage;
        string focus = "", lastFocus = "";
        bool probe;
        Text bedButton, chairButton, followButton;
        public bool Reading => page > 0;

        void BuildManuscript()
        {
            probe = Array.IndexOf(Environment.GetCommandLineArgs(), "--yining-probe") >= 0;
            comicButton = Btn(drawer, "翻畫稿", -79, 23, 148, Sea, () => { HideDrawer(); ToggleManuscript(); });
            comicTitle = comicButton.GetComponentInChildren<Text>();
            manuscript = Panel(chat, "請勿翻頁", -338, 14, 464, 390, Paper);
            Label(manuscript, "請 勿 翻 頁     /     沈 以 寧", -56, 164, 295, 35, 18, Ink, TextAnchor.MiddleLeft);
            Btn(manuscript, "收起", 168, 164, 88, Ink, CloseManuscript);
            var art = Rect(manuscript, "Panels", 0, 28, 412, 204);
            inkPanel = art.gameObject.AddComponent<ComicPanel>();
            inkPanel.raycastTarget = false;
            caption = Label(manuscript, "", 0, -103, 428, 50, 17, Ink);
            pageLabel = Label(manuscript, "", 0, -158, 176, 42, 16, Ink);
            previousPage = Btn(manuscript, "上一頁", -153, -157, 105, Ink, () => ReadPage(page - 1));
            nextPage = Btn(manuscript, "下一頁", 153, -157, 105, Plum, () => ReadPage(page + 1));
            bedButton = Btn(drawer, "坐床邊", 79, 23, 148, Sea,
                () => { HideDrawer(); controls.Sit("bed"); }).GetComponentInChildren<Text>();
            chairButton = Btn(drawer, "坐書桌椅", -79, -27, 148, Sea,
                () => { HideDrawer(); controls.Sit("chair"); }).GetComponentInChildren<Text>();
            followButton = Btn(drawer, "一起走", 79, -27, 148, Sea,
                () => { HideDrawer(); client.Room?.ToggleFollow(); }).GetComponentInChildren<Text>();
            client.Sense = Measure;
            client.VisiblePage = () => Reading && manuscript.gameObject.activeInHierarchy && !Modal ? page : 0;
            client.Offered += () => comicTitle.text = hardware ? "看她的畫稿" : "看她的畫稿   M";
            // A physical gaze anchor in the existing reading area, independent of the HUD.
            client.Manuscript = client.World.Find("comic")?.LookPoint;
            if (client.Manuscript)
            {
                var paper = new GameObject("Printed page", typeof(RectTransform), typeof(Canvas));
                var rect = paper.GetComponent<RectTransform>();
                rect.SetParent(client.Manuscript, false);
                rect.localRotation = Quaternion.Euler(90, -5, 0);
                rect.localScale = Vector3.one * .00064f;
                rect.sizeDelta = new Vector2(412, 204);
                var print = paper.GetComponent<Canvas>();
                print.renderMode = RenderMode.WorldSpace;
                print.worldCamera = view;
                paperCopy = paper.AddComponent<ComicPanel>();
                paperCopy.raycastTarget = false;
                paperCopy.Draw(1, "original");
            }
            CloseManuscript();
            ResetAttention();
        }

        void ResetAttention()
        {
            lastDay = client.Date?.day ?? 0;
            focus = lastFocus = "";
            motion = oldDistance = 0;
            sampled = lastCheck = 0;
            gazeStarted = Time.unscaledTime;
            DeferInitiative(gazeStarted);
            flips = revisits = 0;
        }

        public void ToggleManuscript()
        {
            HideDrawer();
            if (Reading) CloseManuscript();
            else ReadPage(1);
        }

        public void CloseManuscript()
        {
            page = 0;
            if (manuscript) manuscript.gameObject.SetActive(false);
            if (comicTitle) comicTitle.text = hardware ? "翻畫稿" : "翻畫稿   M";
        }

        public void ReadPage(int number)
        {
            if (number < 1 || number > 3 || Modal || client.Date?.phase != "playing") return;
            if (client.Ambient) client.CancelTurn();
            if (number != page) flips = Mathf.Min(flips + 1, 999);
            gazeStarted = Time.unscaledTime;
            page = number;
            manuscript.gameObject.SetActive(true);
            string edition = client.Date.edition;
            inkPanel.Draw(page, edition);
            if (paperCopy) paperCopy.Draw(page, edition);
            string print = edition == "keep" ? "留白定稿" : edition == "revise" ? "重畫版" : "鉛筆稿";
            pageLabel.text = print + "    " + number + " / 3";
            caption.text = number == 1 ? "末班車要來了。牠還沒決定，要不要上車。" :
                number == 3 ? "我也還沒決定。那就再坐一會兒。" :
                edition == "revise" ? "紙上多了幾個腳印。" : "　";
            previousPage.interactable = page > 1;
            nextPage.interactable = page < 3;
        }

        void SampleFocus(float now)
        {
            // A controller ray/voice selection has its own locked target.
            // This reports only current head/camera focus, never an old XR pose.
            string id = "";
            if (!Modal && controls.PoseReady)
            {
                var ray = view.ViewportPointToRay(new Vector3(.5f, .5f, 0));
                id = Reading ? "comic" : client.World.Pick(ray)?.Id ?? "";
            }
            if (id == focus) return;
            if (focus.Length > 0) lastFocus = focus;
            if (id == lastFocus && id.Length > 0) revisits = Mathf.Min(999, revisits + 1);
            focus = id;
            gazeStarted = now;
        }

        Senses Measure()
        {
            // Arrival may be submitted before the first LateUpdate of a visit.
            if (lastDay != (client.Date?.day ?? 0)) ResetAttention();
            SampleFocus(Time.unscaledTime);
            var senses = new Senses
            {
                focus = focus, page = page, flips = flips,
                dwell = focus.Length == 0 ? 0 : Mathf.Clamp(Time.unscaledTime - gazeStarted, 0, 3600),
                revisits = revisits, idle = Mathf.Clamp(Time.unscaledTime - activeAt, 0, 3600),
                motion = Mathf.Clamp(motion, -100, 100), distance = Mathf.Clamp(oldDistance, 0, 100),
                interrupted = client.Interrupted
            };
            client.Room?.Observe(senses);
            return senses;
        }

        void DeferInitiative(float now)
        {
            activeAt = now;
            nextThought = now + 8;
            quietChecks = 0;
            consideredFocus = focus;
            consideredPage = page;
        }

        // Schedule opportunities to observe. Only the model decides whether
        // to speak, move, watch, or leave the player in silence.
        bool PollInitiative(float now)
        {
            if (client.Busy || client.State != DialogueState.Idle || client.CanReplayVoice) return false;
            bool changed = page != consideredPage || (focus.Length != 0 && focus != consideredFocus);
            bool settled = changed && now - gazeStarted >= 2 && now - activeAt >= 5 && now - lastCheck >= 8;
            if (now < nextThought && !settled) return false;
            if (!client.Consider()) return false;
            lastCheck = now;
            consideredFocus = focus;
            consideredPage = page;
            if (settled) quietChecks = 0;
            nextThought = now + (++quietChecks == 1 ? 25 : 45);
            return true;
        }

        // A course script reserves an uninterrupted quiet interval explicitly.
        // The probe normally suppresses polling to keep unrelated turns isolated.
        internal bool ObserveQuietInterval(bool begin)
        {
            if (!probe) return false;
            if (begin) DeferInitiative(Time.unscaledTime);
            return PollInitiative(Time.unscaledTime);
        }

        void UpdateAwareness()
        {
            float now = Time.unscaledTime;
            if (client.Date?.phase != "playing" || (!Application.isFocused && !probe) || Modal)
            {
                if (!probe) DeferInitiative(now);
                gazeStarted = now;
                return;
            }
            bedButton.text = controls.Seat == "bed" ? "站起來   E" : "坐床邊   B";
            chairButton.text = controls.Seat == "chair" ? "站起來   E" : "坐書桌椅   C";
            followButton.text = client.Room && client.Room.Following ? "停下來   F" : "一起走   F";
            if (hardware)
            {
                bedButton.text = controls.Seat == "bed" ? "站起來" : "坐床邊";
                chairButton.text = controls.Seat == "chair" ? "站起來" : "坐書桌椅";
                followButton.text = client.Room && client.Room.Following ? "停下來" : "一起走";
            }
            if (lastEdition != client.Date.edition)
            {
                lastEdition = client.Date.edition;
                if (paperCopy) paperCopy.Draw(lastEdition == "original" ? 1 : 2, lastEdition);
            }
            if (lastDay != client.Date.day) ResetAttention();
            var keys = Keyboard.current;
            if (keys != null && !TextFocused)
            {
                if (keys.mKey.wasPressedThisFrame) ToggleManuscript();
                if (Reading && keys.leftArrowKey.wasPressedThisFrame) ReadPage(page - 1);
                if (Reading && keys.rightArrowKey.wasPressedThisFrame) ReadPage(page + 1);
            }
            if (now >= sampled)
            {
                sampled = now + .25f;
                float distance = Vector3.Distance(view.transform.position, client.World.ActorPosition);
                motion = oldDistance > 0 ? distance - oldDistance : 0;
                oldDistance = distance;
                SampleFocus(now);
            }
            if (client.Ambient)
            {
                if (!probe && (TextFocused || input.text.Length > 0)) client.CancelTurn();
                // Observing in the background is not a new player input.
                if (quietChecks == 0 || client.State == DialogueState.Speaking)
                    nextThought = Mathf.Max(nextThought, now + 8);
                return;
            }
            if (probe) return;
            if (!controls.PoseReady || !CanAttend || client.State != DialogueState.Idle)
                DeferInitiative(now);
            else PollInitiative(now);
        }
    }
}
