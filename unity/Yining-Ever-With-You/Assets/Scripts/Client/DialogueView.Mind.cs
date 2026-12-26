using System;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.UI;

namespace Yining
{
    public sealed partial class DialogueView
    {
        RectTransform journalPage, mindPage, pinnedPanel;
        Text mindTitle, pageSwitch, pinLabel, pinnedText, mindFoot;
        bool pinned, polling;
        int generation;
        float refreshAt;
        readonly Text[] axisLabels = new Text[12], axisValues = new Text[12];
        readonly RectTransform[] axisBars = new RectTransform[12];

        void BuildMindPage()
        {
            pageSwitch = Btn(memory, "心情", 126, 192, 134, Plum,
                () => ShowMind(!mindPage.gameObject.activeSelf)).GetComponentInChildren<Text>();
            mindPage = Rect(memory, "Mind", 0, 0, 760, 480);
            mindTitle = Label(mindPage, "", 0, 118, 684, 48, 27, Plum, TextAnchor.MiddleLeft);
            for (int i = 0; i < axisBars.Length; i++)
            {
                float x = i % 2 == 0 ? -178 : 178;
                float y = 68 - (i / 2) * 40;
                axisLabels[i] = Label(mindPage, "", x - 116, y, 96, 36, 17, Ink, TextAnchor.MiddleLeft);
                axisValues[i] = Label(mindPage, "", x + 108, y, 130, 36, 16, Sea, TextAnchor.MiddleRight);
                var track = Panel(mindPage, "Scale", x - 22, y, 100, 8, Blush);
                var bar = Panel(track, "Value", 0, 0, 0, 8, i < 4 ? Plum : Sea);
                bar.anchorMin = bar.anchorMax = bar.pivot = new Vector2(0, .5f);
                axisBars[i] = bar;
            }
            mindFoot = Label(mindPage, "", -79, -192, 525, 62, 16, Muted, TextAnchor.MiddleLeft);
            pinLabel = Btn(mindPage, "釘在角落", 267, -192, 154, Sea, () =>
            {
                pinned = !pinned;
                UpdatePinLabel();
            }).GetComponentInChildren<Text>();
            pinnedPanel = Panel(chat, "Live attitude", -176, -129, 326, 100, Ink, 1);
            pinnedPanel.anchorMin = pinnedPanel.anchorMax = Vector2.one;
            pinnedPanel.GetComponent<Image>().raycastTarget = false;
            pinnedText = Label(pinnedPanel, "", 0, 0, 298, 88, 17, Paper, TextAnchor.MiddleLeft);
            ResetMind();
        }

        void UpdatePinLabel() => pinLabel.text = pinned ? "取消釘選" : "釘在角落";

        void ShowMind(bool visible)
        {
            journalPage.gameObject.SetActive(!visible);
            mindPage.gameObject.SetActive(visible);
            count.gameObject.SetActive(!visible);
            pageSwitch.text = visible ? "記事" : "心情";
            refreshAt = 0;
        }

        void ResetMind()
        {
            if (!mindPage) return;
            generation++;
            pinned = false;
            pinnedPanel.gameObject.SetActive(false);
            mindTitle.text = pinnedText.text = "正在讀取…";
            mindFoot.text = "";
            for (int i = 0; i < axisBars.Length; i++)
            {
                axisValues[i].text = axisLabels[i].text = "";
                axisBars[i].sizeDelta = new Vector2(0, 8);
            }
            UpdatePinLabel();
            ShowMind(false);
        }

        void UpdateMind()
        {
            bool compact = pinned && !Modal && !Reading;
            pinnedPanel.gameObject.SetActive(compact);
            if (!(compact || mindPage.gameObject.activeInHierarchy) || polling || Time.unscaledTime < refreshAt) return;
            refreshAt = Time.unscaledTime + .9f;
            _ = RefreshMind(generation);
        }

        static string ReadingOf(MindGauge gauge)
        {
            string difference = Mathf.Abs(gauge.delta) < .0005f ? "" : gauge.delta.ToString("  +0.000;  -0.000");
            return gauge.value.ToString("0.000") + difference;
        }

        async Task RefreshMind(int request)
        {
            polling = true;
            try
            {
                var result = await client.ReadMind();
                if (!this || request != generation) return;
                if (result?.gauges?.Length != axisBars.Length) throw new AgentException("insight");
                mindTitle.text = result.attitude;
                string brief = result.attitude;
                float biggest = 0;
                string change = "";
                for (int i = 0; i < axisBars.Length; i++)
                {
                    var axis = result.gauges[i];
                    axisLabels[i].text = axis.label;
                    axisValues[i].text = ReadingOf(axis);
                    axisBars[i].sizeDelta = new Vector2(100 * Mathf.Clamp01(axis.value), 8);
                    if (axis.key == "trust") brief += "\n" + axis.label + "  " + ReadingOf(axis);
                    else if (Mathf.Abs(axis.delta) > biggest)
                    {
                        biggest = Mathf.Abs(axis.delta);
                        change = "\n" + axis.label + "  " + ReadingOf(axis);
                    }
                }
                pinnedText.text = brief + change;
                mindFoot.text = $"已記錄 {result.events} 件心理事件。數字為當前值及最近一次變化。\n釘選後可邊對話邊看，回到此頁可隱藏。";
            }
            catch (Exception e) when (e is AgentException || e is System.Net.Http.HttpRequestException ||
                                      e is OperationCanceledException)
            {
                if (this && request == generation)
                    mindTitle.text = pinnedText.text = "同步暫停，正在重新連線…";
            }
            finally { polling = false; }
        }
    }
}
