using System.IO;
using UnityEditor.AssetImporters;
using UnityEngine;

namespace Yining
{
    // A named subasset per movable group keeps the prefab editable without storing binary meshes.
    [ScriptedImporter(3, "yiningroom")]
    public sealed class BedroomImporter : ScriptedImporter
    {
        public override void OnImportAsset(AssetImportContext ctx)
        {
            foreach (var source in Directory.GetFiles("Assets/Scripts/Bedroom", "*.cs"))
                ctx.DependsOnSourceAsset(source.Replace('\\', '/'));

            Mesh first = null;
            foreach (string line in File.ReadAllLines(ctx.assetPath))
            {
                // A detail tag changes geometry only. Never use it in a subasset key.
                if (string.IsNullOrWhiteSpace(line)) continue;
                string[] fields = line.Split('|');
                string name = fields[0].Trim();
                string detail = fields.Length > 1 ? fields[1].Trim() : "";
                if (name.Length == 0 || fields.Length > 2 ||
                    (detail.Length != 0 && !(name == "tea_black" && detail == "orange-peel") &&
                     !(name == "book_01" && detail == "cat-tab")))
                    throw new InvalidDataException("Invalid bedroom entry: " + line);
                Mesh mesh = new BedroomGeometry().Build(name, detail);
                if (!first) first = mesh;
                ctx.AddObjectToAsset(name, mesh);
            }
            ctx.SetMainObject(first);
        }
    }
}
