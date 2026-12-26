using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

namespace Yining
{
    // Generated once by Unity's asset importer. No per-frame procedural work on the headset.
    internal sealed partial class BedroomGeometry
    {
        enum Finish { Plain, Wood, Cloth, Paper, Glow, Metal, Plaster, Ink, Campus, Liquid }

        readonly List<Vector3> vertices = new();
        readonly List<Vector3> normals = new();
        readonly List<Color32> colors = new();
        readonly List<Vector3> surface = new();
        readonly List<int> triangles = new();
        readonly Dictionary<string,Color32> palette = new();

        public Mesh Build(string part, string detail = "")
        {
            switch (part)
            {
                case "Shell": Shell(); break;
                case "Bedding": Bedding(); break;
                case "Window": Window(); break;
                case "Study": Study(); break;
                case "Wardrobe": Wardrobe(); break;
                case "Keepsakes": Keepsakes(); break;
                case "Oak table": OakTable(); break;
                case "tea_oolong": Porcelain("659781", "C6792E"); break;
                case "tea_black": Porcelain("B46053", "903F27", detail == "orange-peel"); break;
                case "water": Porcelain("779EB4", "CBE1E6"); break;
                case "book_01": Binding(false, detail == "cat-tab"); break;
                case "book_02": Binding(true); break;
                case "lamp_01": Lampshade(); break;
                default: throw new ArgumentOutOfRangeException(nameof(part));
            }

            var mesh = new Mesh { name = part };
            if (vertices.Count >= 65535) mesh.indexFormat = IndexFormat.UInt32;
            mesh.SetVertices(vertices);
            mesh.SetNormals(normals);
            mesh.SetColors(colors);
            mesh.SetUVs(0, surface);
            mesh.SetTriangles(triangles, 0);
            mesh.RecalculateBounds();
            return mesh;
        }

        Color32 Pigment(string hex)
        {
            if (palette.TryGetValue(hex, out var c)) return c;
            if (!ColorUtility.TryParseHtmlString("#" + hex, out var color)) throw new FormatException(hex);
            return palette[hex] = color;
        }

        void Vertex(Vector3 p, Vector3 n, Color32 c, Finish finish)
        {
            vertices.Add(p);
            normals.Add(n);
            colors.Add(c);
            surface.Add(new Vector3((int)finish, 0, 0));
        }

        // uv.x selects the material. uv.yz is the only sampled part of the mesh.
        void Artwork(Vector3 center, Vector3 across, Vector3 up, Vector2 lo, Vector2 hi, Finish finish)
        {
            int first = vertices.Count;
            Vector3 normal = Vector3.Cross(up, across).normalized;
            void Corner(float u, float v)
            {
                Vertex(center + (u-.5f)*across + (v-.5f)*up, normal, Color.white, finish);
                surface[^1] = new Vector3((int)finish, Mathf.Lerp(lo.x, hi.x, u), Mathf.Lerp(lo.y, hi.y, v));
            }
            Corner(0,0); Corner(0,1); Corner(1,1); Corner(1,0);
            Quad(first, first+1, first+2, first+3);
        }

        enum Page { Poster, Album, Novel, Comic }

        void Print(Page page, Vector3 center, Vector3 across, Vector3 up)
        {
            Vector2 origin = new((int)page % 2 * .5f, (int)page < (int)Page.Novel ? .5f : 0);
            // Leave a little bleed so adjacent pages cannot show up at an angle.
            Artwork(center, across, up, origin+Vector2.one*.008f, origin+Vector2.one*.492f, Finish.Ink);
        }

        void Quad(int a, int b, int c, int d)
        {
            triangles.Add(a); triangles.Add(b); triangles.Add(c);
            triangles.Add(c); triangles.Add(d); triangles.Add(a);
        }

        void GradientQuad(Vector3 bottomLeft, Vector3 bottomRight, Vector3 topRight, Vector3 topLeft,
            string bottomHex, string topHex)
        {
            int i = vertices.Count;
            Vector3 normal = Vector3.Cross(bottomRight - bottomLeft, topLeft - bottomLeft).normalized;
            Vertex(bottomLeft, normal, Pigment(bottomHex), Finish.Glow);
            Vertex(bottomRight, normal, Pigment(bottomHex), Finish.Glow);
            Vertex(topRight, normal, Pigment(topHex), Finish.Glow);
            Vertex(topLeft, normal, Pigment(topHex), Finish.Glow);
            Quad(i, i+1, i+2, i+3);
        }

        void Grid(int cols, int rows, Func<float,float,Vector3> position, string hex,
            Finish finish = Finish.Plain, bool flip = false)
        {
            int start = vertices.Count, w = cols + 1;
            Color32 paint = Pigment(hex);
            for (int y = 0; y <= rows; y++)
                for (int x = 0; x <= cols; x++)
                    Vertex(position((float)x / cols, (float)y / rows), Vector3.zero, paint, finish);
            for (int y = 0; y <= rows; y++)
            for (int x = 0; x <= cols; x++)
            {
                int i = start + y*w + x;
                Vector3 du = vertices[x < cols ? i+1 : i] - vertices[x > 0 ? i-1 : i];
                Vector3 dv = vertices[y < rows ? i+w : i] - vertices[y > 0 ? i-w : i];
                Vector3 n = Vector3.Cross(du, dv);
                normals[i] = n.sqrMagnitude > 1e-20f ? n * ((flip ? -1 : 1) / Mathf.Sqrt(n.sqrMagnitude)) : Vector3.up;
                if (x == cols || y == rows) continue;
                if (flip) Quad(i, i+w, i+w+1, i+1);
                else Quad(i, i+1, i+w+1, i+w);
            }
        }

        // Rounded boxes have flat middle panels. Only the perimeter gets bevel segments.
        void Box(Vector3 center, Vector3 size, string hex, float radius = 0f,
            Finish finish = Finish.Plain, Vector3 euler = default)
        {
            Quaternion rot = Quaternion.Euler(euler);
            Color32 color = Pigment(hex);
            Vector3 half = size * .5f;
            float r = Mathf.Clamp(radius, 0, .999f * Mathf.Min(half.x, Mathf.Min(half.y, half.z)));
            Vector3 inner = half - Vector3.one * r;
            int n = r > .012f ? 5 : r > .0001f ? 3 : 1;
            float Offset(float h, int j)
            {
                if (n == 1) return j == 0 ? -h : h;
                int k = n / 2;
                return j <= k ? -h + r * j / k : h - r * (n-j) / k;
            }
            for (int axis = 0; axis < 3; axis++)
            for (int sign = -1; sign <= 1; sign += 2)
            {
                int u = (axis + 1) % 3, v = (axis + 2) % 3;
                int first = vertices.Count;
                for (int y = 0; y <= n; y++)
                for (int x = 0; x <= n; x++)
                {
                    Vector3 p = Vector3.zero, normal = Vector3.zero;
                    p[axis] = half[axis] * sign;
                    p[u] = Offset(half[u], x) * sign;
                    p[v] = Offset(half[v], y);
                    normal[axis] = sign;
                    if (n > 1)
                    {
                        Vector3 q = Vector3.Min(inner, Vector3.Max(-inner, p));
                        normal = (p-q).normalized;
                        p = q + normal * r;
                    }
                    Vertex(center + rot * p, rot * normal, color, finish);
                    if (x < n && y < n)
                    {
                        int i = first + y * (n+1) + x;
                        Quad(i, i+1, i+n+2, i+n+1);
                    }
                }
            }
        }

        void Ellipsoid(Vector3 center, Vector3 size, string hex, Finish finish = Finish.Plain,
            Vector3 euler = default, int segments = 16)
        {
            Color32 color = Pigment(hex);
            Quaternion rot = Quaternion.Euler(euler);
            int first = vertices.Count;
            int rings = Mathf.Max(4, segments / 2);
            for (int j = 0; j <= rings; j++)
            for (int i = 0; i < segments; i++)
            {
                float phi = (j/(float)rings - .5f) * Mathf.PI;
                float angle = -i * Mathf.PI * 2 / segments;
                var unit = new Vector3(Mathf.Cos(phi) * Mathf.Cos(angle), Mathf.Sin(phi), Mathf.Cos(phi) * Mathf.Sin(angle));
                var normal = new Vector3(unit.x / size.x, unit.y / size.y, unit.z / size.z).normalized;
                Vertex(center + rot * Vector3.Scale(size * .5f, unit), rot * normal, color, finish);
                if (j == rings) continue;
                int a = first + j * segments + i, b = first + j * segments + (i+1) % segments;
                Quad(a, b, b+segments, a+segments);
            }
        }

        void Rod(Vector3 a, Vector3 b, float radius, string hex, Finish finish = Finish.Plain, int sides = 12) =>
            Taper(a, b, radius, radius, hex, finish, sides);

        void Taper(Vector3 a, Vector3 b, float radiusA, float radiusB, string hex,
            Finish finish = Finish.Plain, int sides = 16)
        {
            Vector3 axis = (b-a).normalized;
            float len = Vector3.Distance(a,b);
            if (len < .00001f) return;
            Vector3 u = Vector3.Cross(axis, Mathf.Abs(axis.y) > .9f ? Vector3.right : Vector3.up).normalized;
            Vector3 v = Vector3.Cross(axis, u);
            Color32 color = Pigment(hex);
            int first = vertices.Count;
            for (int i = 0; i < sides; i++)
            {
                float angle = i * Mathf.PI * 2 / sides;
                Vector3 ray = u * Mathf.Cos(angle) + v * Mathf.Sin(angle);
                Vector3 n = (ray + axis * ((radiusA - radiusB) / len)).normalized;
                Vertex(a + ray * radiusA, n, color, finish);
                Vertex(b + ray * radiusB, n, color, finish);
                Vertex(a + ray * radiusA, -axis, color, finish);
                Vertex(b + ray * radiusB, axis, color, finish);
                int p = first + 4*i, q = first + 4*((i+1)%sides);
                Quad(p, q, q+1, p+1);
                if (i == 0 || i == sides-1) continue;
                triangles.Add(first+2); triangles.Add(q+2); triangles.Add(p+2);
                triangles.Add(first+3); triangles.Add(p+3); triangles.Add(q+3);
            }
        }
    }
}
