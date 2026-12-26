using System;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.UI;

namespace Yining
{
    public sealed partial class DialogueView
    {
        WindowsNameInput nameEditor;
        RectTransform saveActions, library;
        Button createButton, loadButton, older, newer;
        Text libraryStatus;
        readonly Button[] saveRows = new Button[4];
        SaveList catalogue;
        bool creating, fromPause, listing;
        int savePage;
        bool Browsing => library && library.gameObject.activeSelf;

        void PasteName()
        {
            nameEditor.Finish();
            string value = GUIUtility.systemCopyBuffer?.Trim() ?? "";
            if (value.Length > nickname.characterLimit)
            {
                dateNote.text = "名字最多 16 個字，請縮短後再貼上。";
                return;
            }
            if (value.Length > 0) nickname.text = value;
        }

        void BuildSaves()
        {
            saveActions = Rect(card, "Save actions", 0, -126, 450, 46);
            createButton = Btn(saveActions, "新遊戲", -116, 0, 218, Sea, BeginNew);
            loadButton = Btn(saveActions, "讀取存檔", 116, 0, 218, Blush, () => _ = Browse());
            saveActions.gameObject.SetActive(false);

            library = Panel(dateScreen, "Save library", 0, 0, 720, 536, Paper);
            Art(library, PostcardArt.Motif.Cat, 295, 212, Ink);
            Label(library, "讀取存檔", -64, 210, 492, 55, 34, Ink, TextAnchor.MiddleLeft).font = heading;
            Panel(library, "Rule", 0, 170, 628, 1, Blush);
            for (int i = 0; i < saveRows.Length; i++)
            {
                int row = i;
                var button = Btn(library, "Save " + (i + 1), 0, 123 - 74 * i, 628, Blush, () => LoadRow(row));
                button.GetComponent<RectTransform>().sizeDelta = new Vector2(628, 62);
                var label = button.GetComponentInChildren<Text>();
                label.resizeTextForBestFit = true;
                label.resizeTextMinSize = 14;
                label.resizeTextMaxSize = 19;
                saveRows[i] = button;
            }
            libraryStatus = Label(library, "", 0, -157, 630, 42, 17, Muted);
            newer = Btn(library, "上一頁", -218, -211, 192, Blush, () => DrawPage(savePage - 1));
            older = Btn(library, "下一頁", 0, -211, 192, Blush, () => DrawPage(savePage + 1));
            Btn(library, "返回", 218, -211, 192, Sea, Secondary);
            library.gameObject.SetActive(false);
        }

        void SaveActions(bool show)
        {
            saveActions.gameObject.SetActive(show);
            dateNote.gameObject.SetActive(!show);
            if (!show) return;
            bool resume = client.Date.phase is "playing" or "ended";
            createButton.gameObject.SetActive(resume);
            var rect = loadButton.GetComponent<RectTransform>();
            rect.anchoredPosition = new Vector2(resume ? 116 : 0, 0);
            rect.sizeDelta = new Vector2(resume ? 218 : 450, 46);
        }

        async Task EnterSelection()
        {
            Cover(true);
            // RoomCompanion is installed in YiningClient.Start.
            await Task.Yield();
            if (!this) return;
            if (client.FreshVisit)
            {
                client.StartVisit();
                Cover(false);
            }
            else ShowDate();
        }

        bool SelectFromMenu()
        {
            if (client.Busy || client.HandlingItem)
            {
                menuMessage.text = "請等目前的互動結束後再切換。";
                return false;
            }
            resetPending = false;
            fromPause = pause.gameObject.activeSelf;
            pause.gameObject.SetActive(false);
            Cover(true);
            endingPrompt = false;
            return true;
        }

        void BeginNew()
        {
            if (!SelectFromMenu()) return;
            creating = true;
            selectedGender = -1;
            repeatName = false;
            nickname.text = "";
            ProfileStep(true);
            chapter.text = "新遊戲     /     保留原有存檔";
        }

        void LeaveSelection()
        {
            creating = false;
            library.gameObject.SetActive(false);
            card.gameObject.SetActive(true);
            ProfileStep(false);
            if (fromPause)
            {
                Cover(false);
                pause.gameObject.SetActive(true);
                fromPause = false;
            }
            else ShowDate();
        }

        async Task Browse()
        {
            if (listing || !SelectFromMenu()) return;
            card.gameObject.SetActive(false);
            library.gameObject.SetActive(true);
            foreach (var row in saveRows) row.gameObject.SetActive(false);
            older.interactable = newer.interactable = false;
            listing = true;
            libraryStatus.text = "正在整理約會手記…";
            try
            {
                catalogue = await client.ListSaves();
                if (this && Browsing) DrawPage(0);
            }
            catch (Exception)
            {
                if (this) libraryStatus.text = "讀取失敗，請確認本機 Agent 已更新並啟動。";
            }
            finally { listing = false; }
        }

        void DrawPage(int index)
        {
            int count = catalogue.items.Length;
            int pages = Mathf.Max(1, (count + saveRows.Length - 1) / saveRows.Length);
            savePage = Mathf.Clamp(index, 0, pages - 1);
            newer.interactable = savePage > 0;
            older.interactable = savePage + 1 < pages;
            libraryStatus.text = count == 0 ? "尚無存檔" : $"共 {count} 份存檔     /     第 {savePage + 1} 頁，共 {pages} 頁";
            for (int i = 0; i < saveRows.Length; i++)
            {
                int n = savePage * saveRows.Length + i;
                var row = saveRows[i];
                row.gameObject.SetActive(n < count);
                if (n >= count) continue;
                var entry = catalogue.items[n];
                var label = row.GetComponentInChildren<Text>();
                bool current = entry.id == catalogue.current;
                row.interactable = entry.available;
                row.targetGraphic.color = current ? Sea : Blush;
                label.color = current ? Paper : Ink;
                string state = entry.phase switch
                {
                    "ended" => "已道別", "finished" => "已完結", "playing" => "約會中", _ => "未開始"
                };
                string day = entry.day > 0 ? $"第 {entry.day:00} 次 · " : "";
                label.text = entry.available
                    ? $"{(current ? "目前  /  " : "")}{entry.label}      {day}{state}      {entry.updated}"
                    : "這份存檔暫時無法讀取";
            }
        }

        void LoadRow(int index)
        {
            if (listing || client.Busy) return;
            var entry = catalogue.items[savePage * saveRows.Length + index];
            if (entry.available) _ = SelectSave(entry.id);
        }

        async Task SelectSave(string slot, string name = "", string gender = "", string style = "name")
        {
            var statusLine = Browsing ? libraryStatus : dateNote;
            statusLine.text = slot == null ? "正在建立新存檔…" : "正在翻開這份手記…";
            if (!await client.SwitchSave(slot, name, gender, style) && this)
                statusLine.text = "切換失敗，原存檔仍保留。請確認本機 Agent 已更新並重試。";
        }
    }
}
