using System;
using System.Runtime.InteropServices;
using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace Yining
{
    // Give the desktop text field its own Windows text service context. The IME
    // then owns pre-edit and candidate selection, independent of Unity key events.
    [RequireComponent(typeof(YiningTextField))]
    public sealed class WindowsNameInput : MonoBehaviour
    {
        IntPtr edit;
        public bool Editing => edit != IntPtr.Zero;

        internal bool Accepts(PointerEventData data)
        {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
            return GetComponent<YiningTextField>().IsInteractable() && isActiveAndEnabled && data.button == PointerEventData.InputButton.Left &&
                GetComponentInParent<Canvas>().renderMode == RenderMode.ScreenSpaceOverlay;
#else
            return false;
#endif
        }

        internal void Begin()
        {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
            if (Editing || !isActiveAndEnabled || GetComponentInParent<Canvas>().renderMode != RenderMode.ScreenSpaceOverlay) return;
            field = GetComponent<YiningTextField>();
            if (!field.IsInteractable()) return;
            IntPtr window = GetActiveWindow();
            if (window == IntPtr.Zero || !GetClientRect(window, out var area)) return;

            var corners = new Vector3[4];
            field.GetComponent<RectTransform>().GetWorldCorners(corners);
            float x = area.right / (float)Screen.width, y = area.bottom / (float)Screen.height;
            int width = Mathf.RoundToInt((corners[2].x - corners[0].x) * x);
            int height = Mathf.RoundToInt((corners[2].y - corners[0].y) * y);
            if (width < 1 || height < 1) return;
            // WS_CHILD | WS_VISIBLE | WS_BORDER | ES_AUTOHSCROLL
            edit = CreateWindowExW(0, "EDIT", field.text, 0x50800080,
                Mathf.RoundToInt(corners[0].x * x), area.bottom - Mathf.RoundToInt(corners[2].y * y),
                width, height, window, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            if (!Editing) return; // Keep the standard Unity field if the native control is unavailable.
            EventSystem.current.SetSelectedGameObject(null);
            font = CreateFontW(-Mathf.RoundToInt(height * .51f), 0, 0, 0, 400, 0, 0, 0, 1,
                0, 0, 5, 0, "Microsoft YaHei UI");
            SendMessageW(edit, 0x30, font, (IntPtr)1); // WM_SETFONT
            SendMessageW(edit, 0xc5, (IntPtr)field.characterLimit, IntPtr.Zero); // EM_LIMITTEXT
            SendMessageW(edit, 0xb1, IntPtr.Zero, (IntPtr)(-1)); // EM_SETSEL
            context = ImmCreateContext();
            if (context != IntPtr.Zero) previous = ImmAssociateContext(edit, context);
            SetFocus(edit);
            // Only select an installed Chinese layout for this child editor's UI thread.
            // Leave the user's default language and system-wide settings alone.
            originalLayout = GetKeyboardLayout(0);
            selectedLayout = IntPtr.Zero;
            if (!Chinese(originalLayout))
            {
                var layouts = new IntPtr[32];
                int count = GetKeyboardLayoutList(layouts.Length, layouts);
                for (int i = 0; i < count; i++)
                {
                    if (!Chinese(layouts[i])) continue;
                    if (ActivateKeyboardLayout(layouts[i], 0) != IntPtr.Zero) selectedLayout = layouts[i];
                    break;
                }
            }
            enterHeld = Pressed(13);
            escapeHeld = Pressed(27);
            composing = false;
            // Opening an IME does not by itself leave its alphanumeric mode.
            // Only enable native conversion on our own context for a Chinese layout.
            if (context != IntPtr.Zero && (GetKeyboardLayout(0).ToInt64() & 0x3ff) == 4)
            {
                ImmSetOpenStatus(context, true);
                if (ImmGetConversionStatus(context, out uint mode, out uint sentence))
                    ImmSetConversionStatus(context, mode | 1u, sentence); // IME_CMODE_NATIVE
            }
#endif
        }

        public void Finish()
        {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
            if (!Editing) return;
            SyncText();
            if (GetFocus() == edit) SetFocus(GetParent(edit));
            if (context != IntPtr.Zero)
            {
                ImmAssociateContext(edit, previous);
                ImmDestroyContext(context);
                context = IntPtr.Zero;
            }
            if (selectedLayout != IntPtr.Zero && GetKeyboardLayout(0) == selectedLayout)
                ActivateKeyboardLayout(originalLayout, 0);
            DestroyWindow(edit);
            edit = IntPtr.Zero;
            if (font != IntPtr.Zero) DeleteObject(font);
#endif
        }

#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
        YiningTextField field;
        IntPtr font, context, previous;
        IntPtr originalLayout, selectedLayout;
        bool enterHeld, escapeHeld, composing;
        readonly StringBuilder buffer = new StringBuilder(602);
        static bool Chinese(IntPtr layout) => (layout.ToInt64() & 0x3ff) == 4;
        static bool Pressed(int key) => (GetKeyState(key) & 0x8000) != 0;

        void SyncText()
        {
            if (!field || !IsWindow(edit)) return;
            GetWindowTextW(edit, buffer, buffer.Capacity);
            string value = buffer.ToString();
            if (field.text != value) field.text = value;
        }

        void Update()
        {
            if (!Editing) return;
            if (GetFocus() != edit || (UnityEngine.InputSystem.Mouse.current?.leftButton.wasPressedThisFrame == true &&
                !RectTransformUtility.RectangleContainsScreenPoint(field.GetComponent<RectTransform>(),
                    UnityEngine.InputSystem.Mouse.current.position.ReadValue())))
                Finish();
            else
            {
                SyncText();
                bool preedit = context != IntPtr.Zero && ImmGetCompositionStringW(context, 8, IntPtr.Zero, 0) > 0;
                bool enter = Pressed(13), escape = Pressed(27);
                if (!composing && !preedit && (enter && !enterHeld || escape && !escapeHeld))
                {
                    Finish();
                    if (enter) field.onSubmit.Invoke(field.text);
                }
                composing = preedit;
                enterHeld = enter;
                escapeHeld = escape;
            }
        }

        void OnDisable() => Finish();

        [StructLayout(LayoutKind.Sequential)]
        struct ClientArea { public int left, top, right, bottom; }

        [DllImport("user32")] static extern short GetKeyState(int key);
        [DllImport("user32")] static extern int GetKeyboardLayoutList(int size, [Out] IntPtr[] layouts);
        [DllImport("user32")] static extern IntPtr ActivateKeyboardLayout(IntPtr layout, uint flags);
        [DllImport("imm32")] static extern int ImmGetCompositionStringW(IntPtr context, uint index, IntPtr data, uint length);
        [DllImport("user32")] static extern IntPtr GetActiveWindow();
        [DllImport("user32")] static extern bool GetClientRect(IntPtr window, out ClientArea rect);
        [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr CreateWindowExW(uint extra,
            string type, string text, uint style, int x, int y, int w, int h, IntPtr parent, IntPtr menu,
            IntPtr module, IntPtr data);
        [DllImport("user32")] static extern bool IsWindow(IntPtr handle);
        [DllImport("user32")] static extern IntPtr GetParent(IntPtr handle);
        [DllImport("user32")] static extern IntPtr GetFocus();
        [DllImport("user32")] static extern IntPtr SetFocus(IntPtr handle);
        [DllImport("user32")] static extern bool DestroyWindow(IntPtr handle);
        [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr handle,
            StringBuilder text, int count);
        [DllImport("user32")] static extern IntPtr SendMessageW(IntPtr hwnd, uint message, IntPtr w, IntPtr l);
        [DllImport("gdi32", CharSet = CharSet.Unicode)] static extern IntPtr CreateFontW(int height, int width,
            int angle, int orientation, int weight, uint italic, uint underline, uint strike, uint charset,
            uint output, uint clip, uint quality, uint family, string face);
        [DllImport("gdi32")] static extern bool DeleteObject(IntPtr font);
        [DllImport("user32")] static extern IntPtr GetKeyboardLayout(uint thread);
        [DllImport("imm32")] static extern bool ImmGetConversionStatus(IntPtr context, out uint mode, out uint sentence);
        [DllImport("imm32")] static extern bool ImmSetConversionStatus(IntPtr context, uint mode, uint sentence);
        [DllImport("imm32")] static extern IntPtr ImmCreateContext();
        [DllImport("imm32")] static extern IntPtr ImmAssociateContext(IntPtr window, IntPtr context);
        [DllImport("imm32")] static extern bool ImmDestroyContext(IntPtr context);
        [DllImport("imm32")] static extern bool ImmSetOpenStatus(IntPtr context, bool open);
#endif
    }
}
