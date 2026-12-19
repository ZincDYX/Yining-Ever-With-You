using System.IO;
using UnityEditor.AssetImporters;
using UnityEngine;

namespace Yining
{
    // A named subasset per movable group keeps the prefab editable without storing binary meshes.
    [ScriptedImporter(1, "yiningroom")]
    public sealed class BedroomImporter : ScriptedImporter
    {
        public override void OnImportAsset(AssetImportContext ctx)
        {
            foreach (var source in Directory.GetFiles("Assets/Scripts/Bedroom", "*.cs"))
                ctx.DependsOnSourceAsset(source.Replace('\\', '/'));

            Mesh first = null;
            foreach (string line in File.ReadAllLines(ctx.assetPath))
            {
                string name = line.Trim();
                if (name.Length == 0) continue;
                Mesh mesh = new BedroomGeometry().Build(name);
                if (!first) first = mesh;
                ctx.AddObjectToAsset(name, mesh);
            }
            ctx.SetMainObject(first);
        }
    }
}
