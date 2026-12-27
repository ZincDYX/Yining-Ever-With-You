using System;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.AI;
using UnityEngine.InputSystem;
using UnityEngine.UI;
using UnityEngine.XR;
using Devices = UnityEngine.XR.InputDevices;
using Uses = UnityEngine.XR.CommonUsages;

namespace Yining
{
    // A handoff is reported to the agent only after the palm reaches the prop.
    [DefaultExecutionOrder(8700), DisallowMultipleComponent]
    public sealed class WHRoomInteraction : MonoBehaviour
    {
        public enum Place { Table, Shelves, Window, Home, Desk }
        public enum Holder { None, Player, Yining }
        public Holder Owner { get; private set; }
        public string ItemId => item ? item.Id : "";
        public string LastResult { get; private set; } = "idle";
        public event Action<string, string> Result;
        YiningPlayer rig;
        Camera eye;
        YiningClient client;
        DialogueView ui;
        YiningCharacterController actor;
        YiningNavigationController nav;
        NavMeshAgent agent;
        Transform rightArm;
        YiningGestureController gestures;
        Text label;
        double hideAt, deadline;
        bool prevA, prevB, prevY, prevLeft, walking, reaching, xrAtPick, blocked;
        int nextPlace;
        Place route;
        Vector3 destination;
        RoomItem item;
        BoxCollider box;
        Vector3 original;
        Quaternion orientation;
        Transform wrist;
        readonly RaycastHit[] hits = new RaycastHit[24];
        readonly Collider[] overlaps = new Collider[24];
        bool Free => client && ui && ui.Ready && !ui.BlocksMovement &&
            !client.Busy && client.State != DialogueState.Review && rig && rig.enabled && rig.PoseReady &&
            client.Date?.phase == "playing" && client.Room && !client.Room.Opening && !ui.Reading;
        bool Valid => actor && nav && agent && agent.isActiveAndEnabled && agent.isOnNavMesh && eye;
        double Now => Time.realtimeSinceStartupAsDouble;

        void Start()
        {
            rig = GetComponent<YiningPlayer>();
            eye = GetComponentInChildren<Camera>();
            client = FindFirstObjectByType<YiningClient>();
            if (client) ui = client.GetComponent<DialogueView>();
            actor = FindFirstObjectByType<YiningCharacterController>();
            if (!actor) { enabled = false; return; }
            nav = actor.GetComponent<YiningNavigationController>();
            agent = actor.GetComponent<NavMeshAgent>();
            gestures = actor.GetComponent<YiningGestureController>();
            var anim = actor.GetComponent<Animator>();
            if (anim && anim.isHuman) rightArm = anim.GetBoneTransform(HumanBodyBones.RightUpperArm);
            wrist = new GameObject("WH wrist goal").transform;
            wrist.SetParent(actor.transform, false);
            Debug.Log("[WH/Room] bedroom v5 ready 1=table 2=shelves 3=window 4=home 5=take 6=offer 0=reset", this);
        }

        void Report(string status)
        {
            LastResult = status;
            string target = item ? item.Id : route.ToString();
            Debug.Log($"[WH/Room] {status} target={target} owner={Owner} route={route} walking={walking}", this);
            if (!label)
            {
                foreach (Canvas canvas in FindObjectsByType<Canvas>(FindObjectsSortMode.None))
                {
                    if (canvas.name != "Dialogue") continue;
                    var source = canvas.GetComponentInChildren<Text>();
                    if (!source) break;
                    var go = new GameObject("WH status", typeof(RectTransform), typeof(Text), typeof(Outline));
                    go.transform.SetParent(canvas.transform, false);
                    label = go.GetComponent<Text>();
                    label.font = source.font;
                    label.fontSize = 19;
                    label.raycastTarget = false;
                    label.alignment = TextAnchor.MiddleCenter;
                    label.rectTransform.anchoredPosition = new Vector2(0, 185);
                    label.rectTransform.sizeDelta = new Vector2(850, 44);
                    break;
                }
            }
            if (label) label.text = InteractionHint(status, rig && rig.Hardware);
            hideAt = Now + 3;
            Result?.Invoke(target, status);
        }

        static string InteractionHint(string status, bool xr)
        {
            string take = xr ? "右手 A" : "左鍵";
            string offer = xr ? "左扳機" : "左鍵";
            return status switch
            {
                "select_drink_or_book" or "take_item_first" => $"對準書、水或茶，按 {take} 拿起。",
                "held_by_player" or "received" or "already_held_use_H" => xr ? $"靠近以寧，按 {offer} 遞給她。按 A 放回。" : "點以寧遞給她，點別處放回。",
                "held_by_yining" or "awaiting_receive" or "use_G_to_receive" => $"以寧拿著物品。靠近並對準它，按 {take} 接過。",
                "stand_up_first" or "too_far_use_1_for_table" => "靠近以寧再遞給她。",
                "bring_hand_closer" or "move_item_toward_yining" => "再靠近一點，讓手碰得到物品。",
                "motion_blocked" => "手上的東西碰到了，稍微挪一下。",
                "hold_item_steady" => "等手裡的東西穩住再遞給她。",
                "step_back" => "太近了，稍微退一步。",
                "occluded" or "unavailable" => "請靠近物品，確認中間沒有遮擋。",
                "offering" => "正在遞給以寧…",
                "lifting" or "picking_up" => "正在拿起…",
                "walking" => "以寧正在走過去…",
                "arrived" => "以寧到了。",
                "restored" or "rolled_back" or "delivery_rolled_back" => "物品已放回原位。",
                "cancelled" => "已取消互動。",
                "hand_not_tracked" => "請確認手把追蹤。",
                "wait_for_arrival" or "wait_for_exchange" or "wait_for_pickup" or "actor_busy" or "action_busy" =>
                    "等目前的動作完成後再試。",
                _ => "這次沒能完成動作，請調整位置再試。"
            };
        }

        // Direct, explicit UI/confirmed ASR commands only. No model output or coordinates.
        public static bool ParseRoom(string text, out string target, out string label)
        {
            target = label = "";
            if (string.IsNullOrWhiteSpace(text) || text.Length > 96) return false;
            string s = System.Text.RegularExpressions.Regex.Replace(text, @"\s+", "")
                .TrimEnd('。', '.', '!', '！', '吧', '呀', '哦', '喔', '啊');
            s = System.Text.RegularExpressions.Regex.Replace(s,
                @"^(?:(?:沈?以[宁寧]|[Yy]ining)[,，]?)?(?:(?:请|請|麻[煩烦])你?[,，]?)?(?:帮我|幫我)?", "");
            if (System.Text.RegularExpressions.Regex.IsMatch(s,
                @"^(?:坐|坐下[来來]?|坐一[会會][儿兒]?|坐一坐|坐到床[边邊上]?|(?:去|到|在|走到)床[边邊上]?(?:坐|坐下[来來]?|坐一坐)|坐在床[边邊上])$"))
            { target="sit"; label="床邊"; return true; }
            if (System.Text.RegularExpressions.Regex.IsMatch(s, @"^(?:站起[来來]?|起身|站好|起立)$"))
            { target="stand"; label="起身"; return true; }
            var give = System.Text.RegularExpressions.Regex.Match(s,
                @"^(?!(?:[递遞]|交|拿|送)[给給]我$)(?:(?:把|將|将|[递遞])?(.+?)(?:[递遞]|拿|送|交|交[还還])?[给給]我|(?:[递遞]|拿|送|交)[给給]我(.+)|[给給]我(?:[递遞]|拿|送)?(.+)|(?:把|將|将)(.+?)(?:拿|[递遞])[过過][来來])$");
            if (give.Success)
            {
                string obj = give.Groups[1].Success ? give.Groups[1].Value :
                    give.Groups[2].Success ? give.Groups[2].Value : give.Groups[3].Success ? give.Groups[3].Value : give.Groups[4].Value;
                if (obj=="它" || obj=="手上的东西" || obj=="手上的東西")
                { target="give/held"; label="手上的東西"; return true; }
                if (!ParseItem(obj,out string objectId,out label)) return false;
                target="give/"+objectId;
                return true;
            }
            if (System.Text.RegularExpressions.Regex.IsMatch(s,@"^(?:[递遞]|交|拿|送)[给給]我$"))
            { target="give/held"; label="手上的東西"; return true; }
            var match = System.Text.RegularExpressions.Regex.Match(s,
                @"^(?:走到|走去|前往|去|移[动動]到|到)(窗[户戶]?|[书書]架|[书書]桌|茶[几幾]|桌子?)(?:[邊边]|旁[邊边]?|前面?|附近|那[邊边])?$");
            if (match.Success)
            {
                switch (match.Groups[1].Value[0])
                {
                    case '窗': target = "Window"; label = "窗邊"; break;
                    case '书': case '書': bool desk = match.Groups[1].Value.EndsWith("桌", StringComparison.Ordinal);
                        target = desk ? "Desk" : "Shelves"; label = desk ? "書桌旁" : "書架旁"; break;
                    default: target = "Table"; label = "茶几旁"; break;
                }
                return true;
            }
            if (System.Text.RegularExpressions.Regex.IsMatch(s, @"^(?:回到?|走回|返回)(?:原位|原[点點]|起[点點]|原[来來]的位置)$"))
            { target = "Home"; label = "原位"; return true; }
            if (s == "物品复位" || s == "物品復位" || s == "放回原位" || s == "把它放回原位")
            { target = "reset"; label = "物品"; return true; }
            match = System.Text.RegularExpressions.Regex.Match(s,
                @"^(?:(?:拿起[来來]?|抓起[来來]?|捡起|撿起|端起[来來]?)(.+)|把(.+)(?:拿起[来來]?|抓起[来來]?|端起[来來]?))$");
            if (!match.Success) return false;
            string noun = match.Groups[1].Success ? match.Groups[1].Value : match.Groups[2].Value;
            return ParseItem(noun,out target,out label);
        }

        static bool ParseItem(string noun,out string target,out string label)
        {
            target=label="";
            noun = System.Text.RegularExpressions.Regex.Replace(noun, @"^(?:桌上(?:的)?)?(?:[这這那一]杯|[这這那]一杯|杯子里的|杯子裡的)?", "");
            switch (noun)
            {
                case "红茶": case "紅茶": target = "tea_black"; label = "紅茶"; return true;
                case "乌龙茶": case "烏龍茶": target = "tea_oolong"; label = "烏龍茶"; return true;
                case "水": case "白开水": case "白開水": case "清水": target = "water"; label = "水"; return true;
                case "第一本书": case "第一本書": target = "book_01"; label = "第一本書"; return true;
                case "第二本书": case "第二本書": target = "book_02"; label = "第二本書"; return true;
                default: return false;
            }
        }

        bool awaitingHand, acceptEdge;

        // Candidate points must have a complete route, body clearance and player separation.
        float SafeWalkCost(Vector3 p)
        {
            if (Flat(p-eye.transform.position).magnitude < .68f ||
                Physics.CheckCapsule(p+Vector3.up*.24f,p+Vector3.up*1.40f,.18f,
                    Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
                return float.PositiveInfinity;
            if (Flat(agent.nextPosition-p).magnitude < .07f) return 0;
            var path = new NavMeshPath();
            if (!agent.CalculatePath(p,path) || path.status != NavMeshPathStatus.PathComplete)
                return float.PositiveInfinity;
            var c = path.corners;
            if (c.Length < 2) return float.PositiveInfinity;
            float length = 0;
            for (int j=1; j<c.Length; j++)
            {
                Vector3 d = Flat(c[j]-c[j-1]), v = Flat(eye.transform.position-c[j-1]);
                float t = Mathf.Clamp01(Vector3.Dot(v,d)/Mathf.Max(.00001f,d.sqrMagnitude));
                if ((v-t*d).magnitude < .62f) return float.PositiveInfinity;
                length += d.magnitude;
            }
            return length;
        }

        bool DeliveryStand(out Vector3 point)
        {
            var filter = new NavMeshQueryFilter { agentTypeID=agent.agentTypeID, areaMask=agent.areaMask };
            Vector3 view = Flat(eye.transform.forward).normalized;
            if (view.sqrMagnitude < .1f) view = Flat(actor.transform.position-eye.transform.position).normalized;
            Vector3 player = eye.transform.position;
            player.y = agent.nextPosition.y;
            point = agent.nextPosition;
            float best = float.PositiveInfinity;
            for (int i=0;i<48;i++)
            {
                float angle = (i%16)*22.5f;
                Vector3 guess = player + Quaternion.Euler(0,angle,0)*view*(.76f+.14f*(i/16));
                if (!NavMesh.SamplePosition(guess,out var hit,.11f,filter) ||
                    Mathf.Abs(hit.position.y-player.y) > .10f) continue;
                Vector3 diff = Flat(hit.position-player);
                float distance = diff.magnitude;
                if (distance < .71f || distance > 1.1f) continue;
                if (Physics.Linecast(hit.position+Vector3.up*1.17f,eye.transform.position,out var block,
                    Physics.DefaultRaycastLayers,QueryTriggerInteraction.Ignore) &&
                    !block.transform.IsChildOf(transform) && !block.transform.IsChildOf(item.transform)) continue;
                float cost = SafeWalkCost(hit.position) + 4f*Mathf.Abs(distance-.86f)
                    + 2.6f*(1f-Vector3.Dot(diff.normalized,view));
                if (cost < best) { point = hit.position; best = cost; }
            }
            return !float.IsInfinity(best);
        }

        async Task<string> WalkHere(Vector3 goal, bool withObject, CancellationToken token)
        {
            destination = goal;
            if (Flat(agent.nextPosition-goal).magnitude < .07f) return "arrived";
            if (!nav.MoveForAction(goal)) return "path_rejected";
            walking = true;
            return await WaitRoute(token,withObject);
        }

        async Task<string> TurnHere(Vector3 forward, bool withObject, CancellationToken token)
        {
            if (Flat(forward).sqrMagnitude < .001f) return "bad_direction";
            Quaternion turnTo = Quaternion.LookRotation(Flat(forward));
            double end = Now + 3;
            while (Now < end)
            {
                token.ThrowIfCancellationRequested();
                if (!this || !isActiveAndEnabled || !Valid) return "not_ready";
                actor.transform.rotation = Quaternion.RotateTowards(actor.transform.rotation,turnTo,175f*Time.deltaTime);
                if (withObject && !FollowPalm()) return "grip_lost";
                if (Quaternion.Angle(actor.transform.rotation,turnTo) < 1f) return "facing";
                await Task.Yield();
            }
            return "timeout";
        }

        void EndOwnedWalk()
        {
            if (walking && nav && nav.IsMoving) nav.StopMoving();
            walking = false;
            commandRunning = false;
        }

        async Task<string> Deliver(string id, CancellationToken token)
        {
            if (id == "held")
            {
                if (!Carrying) return "nothing_to_deliver";
                id = ItemId;
            }
            if (item && (!Carrying || ItemId != id)) return "hands_full";
            if (!Carrying)
            {
                // The existing pickup includes its own navigation and post-contact checks.
                if (id != "tea_black" && id != "tea_oolong" && id != "water" &&
                    id != "book_01" && id != "book_02") return "unknown_target";
                string pick = await RunRoomCommand(id,token);
                if (pick != "held_by_yining") return pick;
            }
            token.ThrowIfCancellationRequested();
            if (!Carrying || ItemId != id) return "grip_lost";
            commandRunning = true;
            bool transferring = false;
            try
            {
                client.RoomHint("我拿好了，現在走到你身邊。");
                for (int attempt=0;attempt<2;attempt++)
                {
                    if (!DeliveryStand(out var goal)) return "no_clear_stand";
                    string result = await WalkHere(goal,true,token);
                    if (result != "arrived") return result;
                    float gap = Flat(eye.transform.position-actor.transform.position).magnitude;
                    if (gap >= .55f && gap <= 1.20f) break;
                    if (attempt == 1) return "player_moved";
                }
                string turn = await TurnHere(eye.transform.position-actor.transform.position,true,token);
                if (turn != "facing") return turn;
                actor.LookAtPlayer();
                acceptEdge = false;
                awaitingHand = true;
                Report("awaiting_receive");
                client.RoomHint(rig.Hardware ? "請把右手靠近物品，按右手 A 鍵接過去。" :
                    "看向我手上的物品，按 G 或數字 5 接取。");
                double end = Now + 25;
                while (Now < end)
                {
                    await Task.Yield();
                    token.ThrowIfCancellationRequested();
                    if (!this || !isActiveAndEnabled || !Valid || !Carrying || ItemId != id ||
                        xrAtPick != rig.Hardware || !FollowPalm()) return "grip_lost";
                    if (Flat(eye.transform.position-actor.transform.position).magnitude > 1.35f) return "player_moved";
                    if (!acceptEdge) continue;
                    acceptEdge = false;
                    if (!Hand(out var hand)) { client.RoomHint("沒有偵測到右手，請再試一次。"); continue; }
                    Vector3 delta = Center-eye.transform.position;
                    bool near = rig.Hardware ? Vector3.Distance(hand,Center) <= .25f :
                        delta.magnitude < 1.25f && Vector3.Angle(eye.transform.forward,delta) < 42f;
                    if (!near)
                    {
                        client.RoomHint(rig.Hardware ? "右手再靠近物品一點，再按 A。" : "請按住右鍵對準物品，再按 G。");
                        continue;
                    }
                    if (!Clear(Center,hand-Center))
                    { client.RoomHint("中間有東西擋住了，請換個角度再接。"); continue; }
                    awaitingHand = false;
                    transferring = true;
                    double until = Now + 1.6;
                    while (Now < until)
                    {
                        await Task.Yield();
                        token.ThrowIfCancellationRequested();
                        if (!this || !isActiveAndEnabled || !Valid || !Carrying || ItemId!=id ||
                            !item.Available || !actor.IsReaching || !gestures || !gestures.RightHand || xrAtPick!=rig.Hardware ||
                            !Hand(out hand) || Vector3.Distance(hand,gestures.RightHand.position) > (rig.Hardware ? .40f : 1.10f))
                            return "transfer_lost";
                        if (!MoveItem(hand)) return "transfer_blocked";
                        if (Vector3.Distance(Center,hand) > .04f) continue;
                        ReleaseArm();
                        Owner = Holder.Player;
                        transferring = false;
                        Report("received");
                        return "delivered";
                    }
                    return "transfer_lost";
                }
                return "not_received";
            }
            finally
            {
                awaitingHand = acceptEdge = false;
                EndOwnedWalk();
                if (item && Owner == Holder.Yining && (transferring || !FollowPalm()))
                    Restore("delivery_rolled_back");
            }
        }


        internal bool OwnsArm => reaching || armOwned || Owner == Holder.Yining;
        internal bool ReadyForCommand => isActiveAndEnabled && Valid && rig && rig.PoseReady &&
            client && client.Date?.phase == "playing" && !commandRunning && !reaching && !lifting;
        internal bool Holding => item;
        internal bool ControlsBody => OwnsArm || commandRunning || walking;
        internal bool TravelLocked => reaching || lifting || commandRunning || walking || (armOwned && !Carrying);
        internal bool IsCarried(Collider hit) => box && hit == box;
        bool commandRunning;
        CharacterController capsule;
        float reachLostAt;

        // Keep world and selection queries active. Only the player's own capsule
        // must never collide with a prop swept towards the camera or the wrist.
        void BindProp(RoomItem selected, BoxCollider shape)
        {
            item = selected;
            box = shape;
            original = item.transform.position;
            orientation = item.transform.rotation;
            xrAtPick = rig.Hardware;
            capsule = GetComponent<CharacterController>();
            SyncCollision();
        }

        void SyncCollision()
        {
            if (box && capsule && capsule.enabled && !Physics.GetIgnoreCollision(capsule, box))
                Physics.IgnoreCollision(capsule, box, true);
        }
        bool Carrying => item && box && Owner == Holder.Yining && armOwned && !reaching;
        internal void Observe(Senses senses, string handed)
        {
            if (!item || !item.Available) return;
            if (Owner == Holder.Player) senses.held = item.Id;
            if (Owner != Holder.Yining) return;
            senses.partner_held = item.Id;
            if (handed == item.Id) senses.handed = item.Id;
        }

        internal static bool Portable(string id) => id is "tea_oolong" or "tea_black" or "water" or "book_01" or "book_02";

        internal bool Interact(RoomItem aimed, Ray ray)
        {
            if (!Free || !Valid || rig.Hardware) return false;
            if (Owner == Holder.Player)
            {
                if (reaching) return true;
                var chest = client.Room.Position + Vector3.up * (client.Room.Seated ? 1.03f : 1.25f);
                var head = client.Room.Head;
                float angle = Vector3.Angle(ray.direction, chest - ray.origin);
                if (head) angle = Mathf.Min(angle, Vector3.Angle(ray.direction, head.position - ray.origin));
                if (angle < 28f) Offer();
                else Restore("restored");
                return true;
            }
            if (!aimed || !Portable(aimed.Id) || (item && item != aimed)) return false;
            if (Vector3.Distance(eye.transform.position, aimed.LookPoint.position) > 2.25f) return false;
            client.SelectTarget(aimed.Id);
            Take();
            return true;
        }

        // The tracked hand bone is the wrist. Keep the prop in the cupped palm
        // and offset its centre by the actual radius instead of burying the wrist.
        Vector3 Palm
        {
            get
            {
                float radius = Mathf.Clamp(box.bounds.extents.x, .035f, .085f);
                return gestures.RightHand.position + actor.transform.forward * .07f
                    - actor.transform.right * (radius + .018f) + Vector3.up * .02f;
            }
        }

        bool sipPending;
        float sipAngle;
        float sipTime;
        Vector3 restOffset;

        void Sip()
        {
            // Let her finish speaking first. The target stays within the IK solver's reach.
            if (sipTime == 0 && (client.Busy || !actor.IsReaching)) return;
            sipTime += Time.deltaTime;
            float amount = Mathf.SmoothStep(0, 1, Mathf.Min(sipTime / .85f, (2.4f - sipTime) / .85f));
            sipAngle = -9f * amount;
            var root = actor.transform;
            var rim = actor.Head.position + root.forward * .145f + Vector3.up * .068f;
            var cup = rim - Vector3.up * Mathf.Clamp(box.bounds.extents.y, .045f, .135f);
            var end = cup - (Palm - gestures.RightHand.position) - rightArm.position;
            var local = root.InverseTransformDirection(end);
            // Never cross the 14 cm singularity guard in Arm.CanTarget during the sip.
            local.z = Mathf.Max(.18f, local.z);
            local.x = Mathf.Max(-.12f, local.x);
            var offset = Vector3.Lerp(restOffset, Vector3.ClampMagnitude(local, .39f), amount);
            wrist.position = rightArm.position + root.TransformDirection(offset);
            if (sipTime >= 2.4f)
            {
                sipTime = 0;
                sipPending = false;
            }
        }

        bool FollowPalm()
        {
            if (!Carrying || !actor || !gestures || !gestures.RightHand || !item.Available) return false;
            if (sipPending && actor.Head) Sip();
            if (!sipPending && !awaitingHand)
            {
                // The shoulder, not the root, moves through the seat blend and walk cycle.
                Vector3 anchor = rightArm.position + actor.transform.TransformDirection(new Vector3(.075f, -.17f, .29f));
                wrist.position = Vector3.MoveTowards(wrist.position, anchor, Time.deltaTime * 1.65f);
            }
            if (actor.IsReaching || sipPending) reachLostAt = 0;
            else if (reachLostAt == 0) reachLostAt = Time.unscaledTime;
            else if (Time.unscaledTime - reachLostAt > .45f) return false;
            if (item.Id is "water" or "tea_oolong" or "tea_black")
            {
                // The handle is on local +X. Turn it toward the supporting hand.
                var hold = actor.transform.rotation * Quaternion.Euler(sipAngle, 0, 0);
                item.transform.rotation = Quaternion.RotateTowards(item.transform.rotation, hold, 310 * Time.deltaTime);
            }
            return MoveItem(Palm) && Vector3.Distance(Center, Palm) <= .20f;
        }

        // Use the nav controller's Acting-only entry while the client's turn lock is held.
        internal async Task<string> RunRoomCommand(string target, CancellationToken token)
        {
            if (!isActiveAndEnabled || !Valid || !client || client.State != DialogueState.Acting)
                return "not_ready";
            if (commandRunning || nav.IsMoving || walking || lifting || reaching) return "action_busy";
            if (target == "reset")
            {
                if (!item) return "empty_hands";
                Restore("restored");
                return "restored";
            }
            token.ThrowIfCancellationRequested();
            if (target.StartsWith("give/",StringComparison.Ordinal))
                return await Deliver(target.Substring(5),token);
            bool move = Enum.TryParse<Place>(target, out var place) && Enum.IsDefined(typeof(Place),place);
            if (item && !Carrying && !(move && Owner == Holder.Player)) return "hands_full";
            bool carried = Carrying;
            if (!move && carried) return ItemId == target && FollowPalm() ? "held_by_yining" : "hands_full";
            commandRunning = true;
            bool success = false;
            try
            {
                token.ThrowIfCancellationRequested();
                if (move)
                {
                    if (!TryGo(place)) return LastResult;
                    if (!walking && LastResult != "arrived") return LastResult;
                    if (walking)
                    {
                        string result = await WaitRoute(token, carried, place == Place.Home);
                        if (result != "arrived") return result;
                    }
                    if (carried && !FollowPalm()) return "grip_lost";
                    success = true;
                    return "arrived";
                }
                if (target != "tea_black" && target != "tea_oolong" && target != "water" &&
                    target != "book_01" && target != "book_02") return "unknown_target";
                if (actor.IsGesturing || actor.IsPointing || actor.IsReaching) return "actor_busy";
                if (!gestures || !rightArm || !gestures.RightHand) return "missing_arm";
                var chosen = client.World.Find(target);
                if (!chosen || !chosen.Available || !chosen.TryGetComponent<BoxCollider>(out var shape) ||
                    shape.attachedRigidbody) return "unavailable";
                Vector3 initial = shape.bounds.center;
                if (!PickStand(initial, out destination)) return "no_clear_stand";
                if (Flat(agent.nextPosition - destination).magnitude > .08f)
                {
                    if (!nav.MoveForAction(destination)) return "path_rejected";
                    walking = true;
                    string result = await WaitRoute(token, false);
                    if (result != "arrived") return result;
                }
                if (!chosen || !shape || !chosen.Available || Vector3.Distance(initial,shape.bounds.center) > .04f)
                    return "target_changed";
                if (Flat(initial-actor.transform.position).magnitude > 1.32f) return "out_of_reach";
                BindProp(chosen, shape);
                Owner = Holder.None;
                actor.LookAt(chosen.LookPoint);
                // Offset the torso so the right shoulder faces the object.
                Quaternion goal = Quaternion.LookRotation(Flat(initial-actor.transform.position)) * Quaternion.Euler(0,-8,0);
                double limit = Now + 6;
                bool armReady = false;
                Vector3 lifted = initial + Vector3.up * .21f;
                bool liftedClear = false;
                Report("picking_up");
                while (Now < limit)
                {
                    await Task.Yield();
                    token.ThrowIfCancellationRequested();
                    if (!this || !isActiveAndEnabled || !Valid || !item || !item.Available || !box ||
                        !gestures || !gestures.RightHand || !rightArm || client.World.Find(target) != item)
                        return "unavailable";
                    if (!armOwned)
                    {
                        actor.transform.rotation = Quaternion.RotateTowards(actor.transform.rotation,goal,250f*Time.deltaTime);
                        if (Quaternion.Angle(actor.transform.rotation,goal) > 1) continue;
                        wrist.position = rightArm.position + actor.transform.forward * .34f - Vector3.up * .11f;
                        if (Vector3.Distance(wrist.position,lifted) > 1.02f) return "out_of_reach";
                        if (!actor.Reach(wrist)) return "arm_rejected";
                        armOwned = true;
                        continue;
                    }
                    if (!actor.IsReaching) continue;
                    if (!armReady)
                    {
                        armReady = true;
                        if (Vector3.Distance(initial,Center) > .04f) return "target_changed";
                    }
                    // Assisted pickup: raise clear of the tabletop before sweeping toward the open palm.
                    Vector3 palm = Palm;
                    if (!MoveItem(liftedClear ? palm : lifted)) return "pickup_blocked";
                    if (!liftedClear) { liftedClear = Vector3.Distance(Center,lifted) < .01f; continue; }
                    if (Vector3.Distance(Center,palm) > .035f) continue;
                    Owner = Holder.Yining;
                    success = true;
                    Report("held_by_yining");
                    return "held_by_yining";
                }
                return "reach_timeout";
            }
            finally
            {
                commandRunning = false;
                if (walking && nav && nav.IsMoving) nav.StopMoving();
                walking = false;
                if (!success && item && Owner != Holder.Player && (!carried || !FollowPalm())) Restore("rolled_back");
            }
        }

        async Task<string> WaitRoute(CancellationToken token, bool carrying, bool home = false)
        {
            double until = Now + 17;
            while (nav && nav.IsMoving)
            {
                await Task.Yield();
                token.ThrowIfCancellationRequested();
                if (!this || !isActiveAndEnabled || !Valid) return "not_ready";
                if (Now > until) return "timeout";
                if (carrying && !FollowPalm()) return "grip_lost";
            }
            walking = false;
            if (!nav || !nav.HasReachedDestination) return nav ? nav.LastResult : "not_ready";
            if (!home && Vector3.Distance(agent.nextPosition,destination) > .16f)
                return "position_mismatch";
            Report("arrived");
            return "arrived";
        }

        bool PickStand(Vector3 center, out Vector3 stand)
        {
            Vector3 start = agent.nextPosition;
            stand = start;
            var filter = new NavMeshQueryFilter { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };
            var path = new NavMeshPath();
            float best = float.PositiveInfinity;
            for (int i = -1; i < 96; i++)
            {
                float a = i * Mathf.PI / 12f;
                Vector3 guess = i < 0 ? start : center + new Vector3(Mathf.Cos(a),0,Mathf.Sin(a)) * (.72f + .16f*(i/24));
                guess.y = start.y;
                if (!NavMesh.SamplePosition(guess,out var hit,.14f,filter) || Mathf.Abs(hit.position.y-start.y) > .10f) continue;
                Vector3 p = hit.position;
                float gap = Flat(center-p).magnitude;
                if (gap < .52f || gap > 1.24f || Flat(eye.transform.position-p).magnitude < .68f) continue;
                if (Physics.CheckCapsule(p+Vector3.up*.24f,p+Vector3.up*1.40f,.18f,
                    Physics.DefaultRaycastLayers,QueryTriggerInteraction.Ignore)) continue;
                float score = 4f * Mathf.Abs(.82f-gap);
                if (Flat(start-p).magnitude > .08f)
                {
                    if (!agent.CalculatePath(p,path) || path.status != NavMeshPathStatus.PathComplete) continue;
                    var corners = path.corners;
                    if (corners.Length < 2) continue;
                    for (int j=1;j<corners.Length;j++)
                    {
                        Vector3 v = Flat(eye.transform.position - corners[j-1]);
                        Vector3 segment = Flat(corners[j] - corners[j-1]);
                        float t = Mathf.Clamp01(Vector3.Dot(v,segment)/Mathf.Max(.00001f,segment.sqrMagnitude));
                        if ((v-t*segment).magnitude < .62f) { score = float.PositiveInfinity; break; }
                        score += segment.magnitude;
                    }
                }
                if (score < best) { stand = p; best = score; }
            }
            Debug.Log($"[WH/Room] pickup center={center:F3} stand={stand:F3} cost={best:F2}",this);
            return !float.IsInfinity(best);
        }

        static Vector3 Flat(Vector3 v) => Vector3.ProjectOnPlane(v, Vector3.up);

        bool Refuse(string why)
        {
            Report(why);
            return false;
        }

        // Points are on the accessible side of the furniture, not on the model pivots.
        bool TryGo(Place place)
        {
            if (client && client.Room && client.Room.Seated) return Refuse("stand_up_first");
            if ((!commandRunning && !Free) || !Valid) return Refuse("not_ready");
            if (walking || nav.IsMoving) return Refuse("wait_for_arrival");
            bool carry = commandRunning && Carrying;
            if (item && !carry && (Owner != Holder.Player || lifting || reaching)) return Refuse("finish_exchange_or_reset");
            if (actor.IsPointing || (actor.IsReaching && !carry) || actor.IsGesturing) return Refuse("actor_busy");
            route = place;
            if (place == Place.Home)
            {
                if (!(commandRunning ? nav.ReturnForRoom() : nav.ReturnHome())) return Refuse("path_rejected");
                walking = nav.IsMoving;
                Report(walking ? "walking" : nav.LastResult);
                return true;
            }
            // Floor approach points in the baked YiningDemo bedroom, in Room-local space.
            var room = GameObject.Find("Room");
            if (!room) return Refuse("landmark_missing");
            string path;
            Vector3 local;
            switch (place)
            {
                case Place.Table: path = "Tea table"; local = new Vector3(-.60f,0,.53f); break;
                case Place.Shelves: path = "Bedroom/Study/Bookcase"; local = new Vector3(-.78f,0,-1.30f); break;
                case Place.Window: path = "Bedroom/Window"; local = new Vector3(-.30f,0,-1.48f); break;
                case Place.Desk: path = "Bedroom/Study/Desk"; local = new Vector3(-.62f,0,.05f); break;
                default: return Refuse("unknown_target");
            }
            var landmark = room.transform.Find(path);
            if (!landmark || !landmark.gameObject.activeInHierarchy) return Refuse("landmark_missing");
            Vector3 ideal = room.transform.TransformPoint(local);
            ideal.y = agent.nextPosition.y;
            var filter = new NavMeshQueryFilter { agentTypeID = agent.agentTypeID, areaMask = agent.areaMask };
            var test = new NavMeshPath();
            float best = float.PositiveInfinity;
            int mesh = 0, near = 0, occupied = 0, partial = 0, crosses = 0;
            for (int i = 0; i <= 36; i++)
            {
                float angle = i * Mathf.PI / 6f;
                float radius = i == 0 ? 0 : i <= 12 ? .24f : i <= 24 ? .48f : .72f;
                Vector3 p = ideal + new Vector3(Mathf.Sin(angle),0,Mathf.Cos(angle)) * radius;
                if (!NavMesh.SamplePosition(p, out var hit, .16f, filter) ||
                    Mathf.Abs(hit.position.y - ideal.y) > .10f) { mesh++; continue; }
                float gap = Flat(hit.position - eye.transform.position).magnitude;
                if (gap < .68f) { near++; continue; }
                if (Physics.CheckCapsule(hit.position + Vector3.up * .24f, hit.position + Vector3.up * 1.4f,
                    .18f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)) { occupied++; continue; }
                if (!agent.CalculatePath(hit.position, test) || test.status != NavMeshPathStatus.PathComplete)
                { partial++; continue; }
                Vector3[] corners = test.corners;
                float score = 3f * Vector3.Distance(ideal,hit.position);
                if (place == Place.Table) score += 5f * Mathf.Abs(gap - .94f);
                for (int j = 1; j < corners.Length; j++)
                {
                    Vector3 segment = Flat(corners[j] - corners[j-1]);
                    Vector3 v = Flat(eye.transform.position - corners[j-1]);
                    float t = Mathf.Clamp01(Vector3.Dot(v,segment) / Mathf.Max(.00001f,segment.sqrMagnitude));
                    if ((v - t * segment).magnitude < .62f) { crosses++; score = float.PositiveInfinity; break; }
                    score += segment.magnitude;
                }
                if (score < best) { best = score; destination = hit.position; }
            }
            if (float.IsInfinity(best))
            {
                Debug.Log($"[WH/Room] {place} ideal={ideal:F2} mesh={mesh} near_player={near} occupied={occupied} incomplete_path={partial} crosses_player={crosses}", this);
                return Refuse("no_clear_stand");
            }
            Debug.Log($"[WH/Room] {place} stand={destination:F2} player_gap={Flat(destination-eye.transform.position).magnitude:F2}m",this);
            if (Vector3.Distance(agent.nextPosition,destination) < .08f) { Report("arrived"); return true; }
            if (!(commandRunning ? nav.MoveForAction(destination) : nav.MoveTo(destination))) return Refuse("path_rejected");
            walking = true;
            Report("walking");
            return true;
        }

        bool Hand(out Vector3 point)
        {
            point = default;
            if (!eye || !rig) return false;
            if (!rig.Hardware)
            {
                point = eye.transform.TransformPoint(new Vector3(.12f,-.28f,.49f));
                return true;
            }
            var hand = Devices.GetDeviceAtXRNode(XRNode.RightHand);
            var head = Devices.GetDeviceAtXRNode(XRNode.CenterEye);
            if (!head.isValid) head = Devices.GetDeviceAtXRNode(XRNode.Head);
            if (!hand.isValid || !hand.TryGetFeatureValue(Uses.isTracked,out var tracked) || !tracked ||
                !hand.TryGetFeatureValue(Uses.devicePosition, out var grip) ||
                !head.TryGetFeatureValue(Uses.isTracked,out var headTracked) || !headTracked ||
                !head.TryGetFeatureValue(Uses.devicePosition, out var center)) return false;
            // Use the same tracking-space offset as the camera in Floor and Device modes.
            point = eye.transform.position + transform.TransformVector(grip - center);
            return (point - eye.transform.position).sqrMagnitude < 2.25f;
        }

        bool Other(Collider c) => c && c != box && !c.transform.IsChildOf(item.transform) &&
            !c.transform.IsChildOf(transform);
        float nextPickLog;
        bool Clear(Vector3 center, Vector3 delta)
        {
            Vector3 half = Vector3.Scale(box.size * .48f, box.transform.lossyScale);
            half = new Vector3(Mathf.Abs(half.x),Mathf.Abs(half.y),Mathf.Abs(half.z));
            float d = delta.magnitude;
            if (d > .0001f)
            {
                int n = Physics.BoxCastNonAlloc(center,half,delta/d,hits,box.transform.rotation,d,
                    Physics.DefaultRaycastLayers,QueryTriggerInteraction.Ignore);
                if (n == hits.Length) return false;
                for (int i=0;i<n;i++) if (Other(hits[i].collider))
                {
                    if (ItemId == "book_02" && Time.unscaledTime >= nextPickLog)
                    {
                        nextPickLog = Time.unscaledTime + .5f;
                        Debug.LogWarning($"[WH/Pick] book_02 blocked_by={hits[i].collider.name} center={center:F3} delta={delta:F3}", this);
                    }
                    return false;
                }
            }
            int count = Physics.OverlapBoxNonAlloc(center+delta,half,overlaps,box.transform.rotation,
                Physics.DefaultRaycastLayers,QueryTriggerInteraction.Ignore);
            if (count == overlaps.Length) return false;
            for (int i=0;i<count;i++) if (Other(overlaps[i]))
                {
                    if (ItemId == "book_02" && Time.unscaledTime >= nextPickLog)
                    {
                        nextPickLog = Time.unscaledTime + .5f;
                        Debug.LogWarning($"[WH/Pick] book_02 blocked_by={overlaps[i].name} center={center:F3} delta={delta:F3}", this);
                    }
                    return false;
                }
            return true;
        }

        Vector3 Center => box.transform.TransformPoint(box.center);
        bool MoveItem(Vector3 target)
        {
            Vector3 start = Center;
            Vector3 step = Vector3.ClampMagnitude(target - start, (Carrying && walking ? 4.6f : 2.4f) * Mathf.Min(.05f,Time.deltaTime));
            if (!Clear(start,step)) return false;
            item.transform.position += step;
            return true;
        }

        public bool Take()
        {
            if (!Free || !Valid) return Refuse("not_ready");
            if (nav.IsMoving || walking || reaching || lifting) return Refuse("action_busy");
            if (!Hand(out var hand)) return Refuse("hand_not_tracked");
            if (Owner == Holder.Yining)
            {
                if (!actor.IsReaching || !item || !box) return Refuse("grip_not_ready");
                Vector3 delta = Center - eye.transform.position;
                bool close = rig.Hardware ? Vector3.Distance(hand,Center) <= .22f :
                    delta.magnitude < 1.15f && Vector3.Angle(eye.transform.forward,delta) < 30f;
                if (!close || !Clear(Center,hand-Center))
                { Report("bring_hand_closer"); return false; }
                ReleaseArm();
                Owner = Holder.Player;
                Report("received");
                return true;
            }
            if (item) return Refuse(Owner == Holder.Player ? "already_held_use_H" : "wait_for_pickup");
            if (!client.World || actor.IsPointing || actor.IsReaching) return Refuse("actor_or_world_busy");
            // A uses the live unobscured controller ray, never the last stale selection.
            string id = rig.Hardware ? rig.WHGrabTarget : client.World.Selected;
            if (!rig.Hardware && string.IsNullOrEmpty(id))
            {
                var aimed = client.World.Pick(new Ray(eye.transform.position, eye.transform.forward));
                id = aimed ? aimed.Id : "";
            }
            if (!Portable(id))
            { Report("select_drink_or_book"); return false; }
            var selected = client.World.Find(id);
            if (!selected || !selected.Available || !selected.TryGetComponent<BoxCollider>(out var shape) ||
                shape.attachedRigidbody || Vector3.Distance(eye.transform.position,shape.bounds.center) > 2.25f)
            { Report("unavailable"); return false; }
            if (Physics.Linecast(eye.transform.position,shape.bounds.center,out var hit,
                Physics.DefaultRaycastLayers,QueryTriggerInteraction.Ignore) &&
                hit.collider.GetComponentInParent<RoomItem>() != selected)
            { Report("occluded"); return false; }
            BindProp(selected, shape);
            lifting = true;
            deadline = Now + 3;
            liftPoint = Center + Vector3.up * .21f;
            Owner = Holder.None;
            client.SelectTarget("");
            Report("lifting");
            return true;
        }

        bool lifting;
        Vector3 liftPoint;
        bool armOwned;
        public bool Offer()
        {
            if (!Free || !Valid) return Refuse("not_ready");
            if (client.Room.Following && !client.Room.Moving && Owner == Holder.Player)
                client.Room.ToggleFollow();
            if (client.Room.Moving || client.Room.Following) return Refuse("wait_for_arrival");
            if (nav.IsMoving || walking) return Refuse("wait_for_arrival");
            if (!item || !box) return Refuse("take_item_first");
            if (reaching || lifting || Owner == Holder.None) return Refuse("wait_for_exchange");
            if (Owner != Holder.Player) return Refuse("use_G_to_receive");
            if (!gestures || !rightArm || !gestures.RightHand) return Refuse("missing_arm");
            if (actor.IsGesturing || actor.IsPointing || actor.IsReaching) return Refuse("actor_busy");
            if (!Hand(out var hand)) return Refuse("hand_not_tracked");
            Vector3 toward = Flat(eye.transform.position - client.Room.Position);
            float gap = toward.magnitude;
            float lag = Vector3.Distance(hand, Center);
            Debug.Log($"[WH/Room] offer player_gap={gap:F2}m item_to_hand={lag:F2}m",this);
            if (gap > 1.35f) return Refuse("bring_hand_closer");
            if (gap < .38f) return Refuse("step_back");
            if (lag > .15f) return Refuse("hold_item_steady");
            facing = Quaternion.LookRotation(toward);
            reaching = true;
            deadline = Now + 4;
            Report("offering");
            return true;
        }
        Quaternion facing;
        void ReleaseArm()
        {
            if (armOwned && actor && actor.isActiveAndEnabled) { actor.ClearPoint(); actor.LookAtPlayer(); }
            sipPending = false;
            reachLostAt = sipAngle = sipTime = 0;
            reaching = armOwned = false;
        }

        void Exchange()
        {
            if (Now > deadline) { ReleaseArm(); Report("reach_timeout"); return; }
            if (!armOwned)
            {
                if (client.Room.Seated)
                    facing = Quaternion.LookRotation(Vector3.RotateTowards(Vector3.left, facing * Vector3.forward, .78f, 0));
                actor.transform.rotation = Quaternion.RotateTowards(actor.transform.rotation,facing,250f*Time.deltaTime);
                if (Quaternion.Angle(actor.transform.rotation,facing)>1f) return;
                Vector3 local = actor.transform.InverseTransformDirection(Center - rightArm.position);
                local.x = Mathf.Clamp(local.x, -.08f, .18f);
                local.y = Mathf.Clamp(local.y, -.18f, .10f);
                local.z = Mathf.Clamp(local.z, .23f, .38f);
                wrist.position = rightArm.position + actor.transform.TransformDirection(Vector3.ClampMagnitude(local, .39f));
                float gap = Vector3.Distance(wrist.position,Center);
                if (gap > .65f)
                {
                    Debug.Log($"[WH/Room] wrist_gap={gap:F2}m limit=0.65m", this);
                    ReleaseArm(); Report("move_item_toward_yining"); return;
                }
                if (!actor.Reach(wrist)) { ReleaseArm(); Report("arm_rejected"); return; }
                armOwned = true;
                return;
            }
            if (!actor.IsReaching || !gestures.RightHand) return;
            Vector3 palm = Palm;
            if (!MoveItem(palm)) { ReleaseArm(); Report("transfer_blocked"); return; }
            if (Vector3.Distance(Center,palm) > .035f) return;
            reaching = false;
            Owner = Holder.Yining;
            Report("held_by_yining");
            restOffset = actor.transform.InverseTransformDirection(wrist.position - rightArm.position);
            sipPending = item.Id is "water" or "tea_oolong" or "tea_black";
            client.ReactToHandoff(item.Id);
        }

        public void ResetLab()
        {
            if (walking && nav && nav.IsMoving) nav.StopMoving();
            walking = false;
            nextPlace = 0;
            if (item) Restore("restored");
            else Report("cancelled");
        }
        void Restore(string why)
        {
            ReleaseArm();
            if (item) item.transform.SetPositionAndRotation(original,orientation);
            if (box && capsule && capsule.enabled) Physics.IgnoreCollision(capsule, box, false);
            capsule = null;
            Owner = Holder.None;
            lifting = blocked = false;
            Report(why);
            item = null;
            box = null;
        }

        static bool Edge(XRNode node, InputFeatureUsage<bool> key, ref bool previous)
        {
            bool down = Devices.GetDeviceAtXRNode(node).TryGetFeatureValue(key, out bool pressed) && pressed;
            bool edge = down && !previous;
            previous = down;
            return edge;
        }
        void LateUpdate()
        {
            if (box) SyncCollision();
            if (label && Now > hideAt && label.text.Length > 0) label.text = "";
            var k = Keyboard.current;
            bool a = Edge(XRNode.RightHand,Uses.primaryButton,ref prevA);
            bool b = Edge(XRNode.RightHand,Uses.secondaryButton,ref prevB);
            bool y = Edge(XRNode.LeftHand,Uses.secondaryButton,ref prevY);
            var left = Devices.GetDeviceAtXRNode(XRNode.LeftHand);
            bool pressed = (left.TryGetFeatureValue(Uses.triggerButton, out var digital) && digital) ||
                (left.TryGetFeatureValue(Uses.trigger, out float axis) && axis >= (prevLeft ? .30f : .67f));
            bool xr = rig && rig.Hardware;
            bool offer = (xr && pressed && !prevLeft) || (k != null && (k.hKey.wasPressedThisFrame || k.digit6Key.wasPressedThisFrame));
            prevLeft = pressed;
            bool grab = (xr && a) || (k != null && (k.gKey.wasPressedThisFrame || k.digit5Key.wasPressedThisFrame));
            bool reset = (xr && b) || (k != null && (k.f10Key.wasPressedThisFrame || k.digit0Key.wasPressedThisFrame));
            int go = -1;
            if (xr && y) go = nextPlace % 4;
            else if (k != null)
            {
                if (k.f7Key.wasPressedThisFrame || k.digit1Key.wasPressedThisFrame) go = 0;
                else if (k.f8Key.wasPressedThisFrame || k.digit2Key.wasPressedThisFrame) go = 1;
                else if (k.f9Key.wasPressedThisFrame || k.digit3Key.wasPressedThisFrame) go = 2;
                else if (k.digit4Key.wasPressedThisFrame) go = 3;
            }
            bool input = reset || go >= 0 || grab || offer;
            if (!client || client.Date?.phase != "playing" || !rig || !rig.PoseReady)
            {
                if (commandRunning && client) client.CancelTurn();
                else if (walking || item) ResetLab();
                return;
            }
            if (commandRunning)
            {
                if (reset && !ui.BlocksMovement) client.CancelTurn();
                else if (Owner == Holder.Player && (!Hand(out var hold) || !MoveItem(hold))) Restore("tracking_or_motion_lost");
                else if (awaitingHand && grab && !ui.BlocksMovement) acceptEdge = true;
                return;
            }
            if (input && ui && !ui.BlocksMovement) client.InterruptObservation();
            // Focusing the text field, ASR review and reply playback must not reset a held item.
            if (Valid && !Free && !walking && (Carrying || (item && Owner == Holder.Player && !reaching)))
            {
                if (Carrying)
                {
                    if (!FollowPalm()) Restore("grip_lost");
                }
                else if (xr != xrAtPick || !Hand(out var heldPoint) || !box || !item.Available)
                    Restore("tracking_or_item_lost");
                else MoveItem(heldPoint);
                return;
            }
            if (!Free || !Valid)
            {
                bool active = walking || item;
                if (active) ResetLab();
                if (active || input)
                    Debug.Log($"[WH/Room] input_blocked valid={Valid} free={Free} ui={ui && ui.BlocksMovement} busy={client && client.Busy} review={client && client.State == DialogueState.Review}",this);
                return;
            }
            if (reset) { ResetLab(); return; }
            if (walking && !nav.IsMoving)
            {
                walking = false;
                Report(nav.HasReachedDestination && route != Place.Home &&
                    Vector3.Distance(agent.nextPosition,destination) > .16f ? "position_mismatch" : nav.LastResult);
            }
            if (go >= 0 && !walking && !lifting && !reaching)
            {
                string text = go == 0 ? "走到茶几旁" : go == 1 ? "走到书架旁" :
                    go == 2 ? "走到窗边" : "回到原位";
                if (client.Submit(text) && xr && y) nextPlace = (nextPlace + 1) % 4;
                return;
            }
            if (!walking && nav.IsMoving && Owner != Holder.Player && !Carrying)
            {
                if (item) Restore("interrupted");
                if (input) Report("external_navigation_busy");
                return;
            }
            if (grab && Owner == Holder.Player && !reaching) Restore("restored");
            else if (grab) Take();
            else if (offer) Offer();
            if (!item) return;
            if (Carrying)
            {
                if (!FollowPalm()) Restore("grip_lost");
                return;
            }
            if (!box || !item.Available || xrAtPick != xr || !Hand(out var hand))
            { Restore("tracking_or_item_lost"); return; }
            // Keep the player's item synced on every frame of a locally requested walk.
            if (reaching) { Exchange(); return; }
            if (Owner == Holder.Yining)
            {
                if (!actor.IsReaching || !gestures || !gestures.RightHand ||
                    !MoveItem(Palm)) Restore("grip_lost");
                return;
            }
            if (lifting && Vector3.Distance(Center,liftPoint) < .01f) lifting = false;
            Vector3 target = lifting ? liftPoint : hand;
            if (!MoveItem(target))
            {
                if (Owner == Holder.None) { Restore("pickup_blocked"); return; }
                if (Vector3.Distance(Center, hand) > .82f) { Restore("restored"); return; }
                if (!blocked) Report("motion_blocked");
                blocked = true;
                return;
            }
            blocked = false;
            if (Owner == Holder.None)
            {
                if (!lifting && Vector3.Distance(hand,Center)<.05f)
                { Owner = Holder.Player; Report("held_by_player"); }
                else if (Now > deadline) Restore("pickup_timeout");
            }
        }
        void OnDisable()
        {
            if (walking || item) ResetLab();
            if (label) label.text = "";
        }
        void OnDestroy()
        {
            if (wrist) Destroy(wrist.gameObject);
            if (label) Destroy(label.gameObject);
        }
    }
}
