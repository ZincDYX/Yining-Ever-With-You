using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;

namespace Yining
{
    //UGUI InputField 读取 BaseInput 的合成文字。仅启用新输入后端时也要支持中文 IME。
    public sealed class YiningIme : BaseInput
    {
        string candidate = "";
        Keyboard keyboard;
        IMECompositionMode mode;
        Vector2 position;

        protected override void OnEnable()
        {
            base.OnEnable();
            BindKeyboard();
        }

        void Update()
        {
            if (keyboard != Keyboard.current) BindKeyboard();
        }

        void BindKeyboard()
        {
            if (keyboard != null) keyboard.onIMECompositionChange -= OnComposition;
            keyboard = Keyboard.current;
            candidate = "";
            if (keyboard == null) return;
            keyboard.onIMECompositionChange += OnComposition;
            if (mode == IMECompositionMode.On) keyboard.SetIMEEnabled(true);
        }

        protected override void OnDisable()
        {
            if (keyboard != null) keyboard.onIMECompositionChange -= OnComposition;
            base.OnDisable();
        }

        void OnComposition(IMECompositionString value) => candidate = value.ToString();
        public override string compositionString => candidate;
        public override IMECompositionMode imeCompositionMode
        {
            get => mode;
            set
            {
                mode = value;
                keyboard?.SetIMEEnabled(value == IMECompositionMode.On);
                if (value != IMECompositionMode.On) candidate = "";
            }
        }

        public override Vector2 compositionCursorPos
        {
            get => position;
            set { position = value; keyboard?.SetIMECursorPosition(value); }
        }
    }
}
