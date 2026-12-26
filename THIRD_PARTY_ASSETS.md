# Asset register and acknowledgements

Review date 2026-12-12. Original acquisition dates of pre-existing assets were not recorded. The repository includes the creator's integrated VRM and project files. All package code is restored from upstream.

## Winter Accessory Set

[Winter Accessory Set](https://booth.pm/zh-cn/items/7828035) by [mioha3 on BOOTH](https://mioha3.booth.pm/). Modified and integrated into the two ribbon hair accessories by 锌镉. Original accessory rights remain with mioha3. No standalone distribution, resale, false authorship or AI training of the accessory. The following permission is quoted with the author's consent.

> アクセサリー単体の再配布でなければ、VRMモデルに組み込んで公開していただいても大丈夫です！
>
> プロフィールのリンクはBOOTHのページをお願いします。また、ライセンス文書に私の返信を引用していただいて大丈夫です。

中文译意：只要不单独再分发该头饰，就可以将其整合进 VRM 模型并公开。个人资料请链接 BOOTH 页面，也可以在许可文档中引用这段回复。

English translation. You may publish the accessory integrated into a VRM model provided you do not redistribute the accessory on its own. Please link to my BOOTH profile. You may quote my reply in the license document.

For this project the creator confirmed the complete VRM and its embedded materials may be published. The download archive, custom item, detached meshes, textures, VRoid sources and separate conversions are excluded. Scope for downstream modified models or an extractable player build requires separate confirmation.

## Other dependencies

| Item and source | Version, change and use | Distribution boundary |
|---|---|---|
| [VRoid Studio](https://vroid.com/en/studio) / pixiv and 锌镉 | 2.17.0 export, original character design and built-in elements, no post-export edits | Integrated file only, see [model scope](MODEL_LICENSE.md) |
| [UniVRM](https://github.com/vrm-c/UniVRM/tree/v0.131.5) / VRM Consortium contributors | UniGLTF and VRM10 v0.131.5 including MToon, unmodified, MIT | Restore through Package Manager. Preserve license notices for any bundled code |
| [Unity](https://unity.com/legal) / Unity Technologies | Editor 6000.7.0f1, universal template, URP, UGUI, Input System, OpenXR, XRI, Burst, editor integration and test packages. Exact dependency graph in [packages-lock](unity/Yining-Ever-With-You/Packages/packages-lock.json) | Project configuration and manifest included. Use upstream package licenses in PackageCache, no Editor, SDK archive or Library distributed |
| [Python](https://www.python.org/psf/license/) and [dependency lock](agent/requirements.txt) | Python 3.10.11, SQLite standard library, FastAPI, Pydantic, HTTPX, Uvicorn, pytest and dependencies, unmodified | Package names and pins only. Reinstall from PyPI. Review installed licenses before bundling binaries |
| Microsoft Windows | OS fonts loaded dynamically, optional OneCore Huihui zh-CN local synthesis | No bundled fonts, voices or synthesized recordings. Check applicable usage terms before distributing media |
| [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) and [faster-qwen3-tts](https://github.com/andimarafioti/faster-qwen3-tts) | Two team-created synthetic references for Qing using VoiceDesign and audio processing, in `config/voice/qing/`. Generated speech only. No human speaker recordings. | The [Base 1.7B model](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) and software are installed separately. No model weights or dependency binaries are redistributed. See [setup](docs/TTS.md). |
| Yining project | Procedural room, primitives, materials, UI, tone generation, gestures and motion curves created here, [animation controls](docs/CHARACTER.md) | Team work, no external animation files or third-party audio clips. Source publication approved. See [scope](LICENSE) |

Model authorship and accessory credit must remain distinct. No Mixamo clips, imitation voices, downloaded music, third-party furniture assets or personal recordings were used.
