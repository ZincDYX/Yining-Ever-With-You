using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.UI;

namespace Yining
{
    // uGUI reads legacy events. In an Input System-only player Windows can
    // deliver the committed IME text only to Keyboard.onTextInput.
    public sealed class YiningTextField : InputField
    {
        readonly StringBuilder committed = new StringBuilder();
        readonly Event legacy = new Event();
        Keyboard keyboard;
        bool composing;
        int compositionFrame = -1;

        // A pointer press normally schedules uGUI focus for the next frame.
        // Leave that frame to the OS if this is a desktop name control.
        public override void OnPointerDown(PointerEventData data)
        {
            if (TryGetComponent<WindowsNameInput>(out var native) && native.Accepts(data)) return;
            base.OnPointerDown(data);
        }

        public override void OnPointerClick(PointerEventData data)
        {
            if (TryGetComponent<WindowsNameInput>(out var native) && native.Accepts(data))
            {
                native.Begin();
                if (native.Editing) return;
            }
            base.OnPointerClick(data);
        }

        public override void OnSelect(BaseEventData eventData)
        {
            base.OnSelect(eventData);
            Attach();
        }

        void Attach()
        {
            if (keyboard == Keyboard.current && keyboard != null) return;
            Detach();
            keyboard = Keyboard.current;
            if (keyboard == null) return;
            keyboard.onTextInput += Receive;
            keyboard.onIMECompositionChange += Composition;
            keyboard.SetIMEEnabled(true);
        }

        void Detach()
        {
            if (keyboard != null)
            {
                keyboard.onTextInput -= Receive;
                keyboard.onIMECompositionChange -= Composition;
            }
            keyboard = null;
            composing = false;
            compositionFrame = -1;
            committed.Clear();
        }

        public override void OnDeselect(BaseEventData eventData)
        {
            Detach();
            base.OnDeselect(eventData);
        }

        protected override void OnDisable()
        {
            Detach();
            base.OnDisable();
        }

        void OnApplicationFocus(bool active)
        {
            if (active && isFocused) Keyboard.current?.SetIMEEnabled(true);
        }

        void Receive(char c)
        {
            if (isFocused && !char.IsControl(c) && c != 0x7f)
                committed.Append(c);
        }

        void Composition(IMECompositionString value)
        {
            if (composing || value.Count > 0) compositionFrame = Time.frameCount;
            composing = value.Count > 0;
        }

        public override void OnUpdateSelected(BaseEventData data)
        {
            if (!isFocused) return;
            Attach();
            bool ime = composing || compositionFrame == Time.frameCount;
            if (keyboard == null || (!ime && committed.Length == 0))
            {
                base.OnUpdateSelected(data);
                return;
            }

            // IME owns Space, Enter, Backspace and the arrows during selection.
            // Consume duplicate legacy characters, retaining shortcuts and editing.
            if (committed.Length != 0)
            {
                Append(committed.ToString());
                committed.Clear();
            }
            while (Event.PopEvent(legacy))
            {
                if (ime || legacy.rawType != EventType.KeyDown || legacy.character >= ' ') continue;
                if (KeyPressed(legacy) != EditState.Finish) continue;
                if (!wasCanceled) SendOnSubmit();
                DeactivateInputField();
                break;
            }
            UpdateLabel();
            data.Use();
        }
    }
}
