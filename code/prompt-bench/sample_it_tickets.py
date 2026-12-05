"""Synthetic IT support tickets and starter rubrics for PromptBench.

The first six tickets have example annotations; the last two are unlabeled.
"""

PROJECT = (
    "IT help-desk handling review",
    "Evaluate how the helpdesk triages, communicates, and follows through on synthetic "
    "IT support incidents and service requests.",
)

INDICATORS = (
    (
        "Triage Quality",
        "Yes if the desk clarifies or uses the available symptoms and business impact and "
        "chooses a timely, proportionate first response or route. No if there is a "
        "judgeable opportunity but triage is materially incomplete or mismatched. "
        "N/A for test or system-only records, or if no desk triage can be judged.",
        {
            "nodes": [
                {
                    "id": "observable_triage",
                    "kind": "question",
                    "question": "Is there a real support issue or request with a judgeable desk triage opportunity?",
                    "context": (
                        "A sparse but real report qualifies when desk handling can be assessed. "
                        "Exclude tests, system-only stubs, and excerpts with no assessable triage opportunity. "
                        "Do not use N/A because the desk failed to triage a discernible issue."
                    ),
                    "demo_terms": "requester, opened by, production monitoring, service request",
                },
                {
                    "id": "evidence_used",
                    "kind": "question",
                    "question": "Does the desk ask about or use the relevant symptoms and business impact?",
                    "context": (
                        "For requests, use the desired outcome in place of symptoms. Consider affected users, "
                        "workarounds, and urgency as relevant. Credit targeted questions and a plan to learn "
                        "what is missing even if the requester can't answer. Do not require a root cause."
                    ),
                    "non_examples": "The requester gives a deadline, but all the desk does is record the title.",
                    "demo_terms": "is this blocking, when is, has this happened, did you try, are packages moving, any missing files",
                },
                {
                    "id": "proportionate_response",
                    "kind": "question",
                    "question": "Does the desk take or route a timely, proportionate first response based on what is known?",
                    "context": (
                        "A safe diagnostic, a plan to recover critical information, a suitable workaround, "
                        "or routing to the right team can count. Judge promptness against known urgency "
                        "and dependencies, not an invented SLA or whether the desk has already fixed the issue."
                    ),
                    "non_examples": "Leaving a time-sensitive access issue in generic intake with no timely route or triage plan.",
                    "demo_terms": "i'm taking, test one job, selected the wireless receiver, i own triage, moved the ticket",
                },
                {
                    "id": "effective_triage",
                    "kind": "and",
                    "inputs": ["evidence_used", "proportionate_response"],
                },
                {
                    "id": "decision",
                    "kind": "ifthen",
                "inputs": ["observable_triage", "effective_triage", "@na"],
                },
            ],
            "output": "decision",
        },
    ),
    (
        "Communication Quality",
        "Yes if the desk acknowledges the issue as appropriate and gives clear, respectful "
        "status, actions, or expectations suited to the audience. No if judgeable "
        "communication is dismissive, misleading, or leaves a material point unclear. "
        "N/A for tests, system-only records, or no judgeable communication opportunity.",
        {
            "nodes": [
                {
                    "id": "observable_communication",
                    "kind": "question",
                    "question": "Can the desk's communication be assessed on a real IT issue or request?",
                    "context": (
                        "Judge both requester-facing and internal updates as applicable. "
                        "A visible missed opportunity to inform the requester can be judged; "
                        "do not infer one from a system-only record or incomplete excerpt."
                    ),
                    "demo_terms": "requester, opened by, production monitoring, service request",
                },
                {
                    "id": "responsive_tone",
                    "kind": "question",
                    "question": "Does the desk respond respectfully and acknowledge or directly address the reported issue as appropriate?",
                    "context": "A relevant reply can acknowledge the problem without a scripted apology. Credit desk turns only.",
                    "examples": (
                        "I understand the tags aren't printing. Please leave the jobs in the queue "
                        "so I can compare them with the printer log."
                    ),
                    "non_examples": "A requester politely explains the issue, and the desk dismisses it as user error.",
                    "demo_terms": "thanks for, please leave, i understand, please don't, is this blocking",
                },
                {
                    "id": "usable_update",
                    "kind": "question",
                    "question": "Does the desk communicate the relevant status, action, or expectation in terms the audience can use?",
                    "context": (
                        "Explain uncertainty rather than announcing an unconfirmed fix or outage. "
                        "Technical details appropriate for an internal handoff may need plain language "
                        "for a requester. Do not require a firm deadline simply to communicate clearly."
                    ),
                    "demo_terms": "i'll update, so i can, no equipment has been reserved, i'm closing, if the log is unavailable",
                },
                {
                    "id": "assessed",
                    "kind": "and",
                    "inputs": ["responsive_tone", "usable_update"],
                },
                {
                    "id": "decision",
                    "kind": "ifthen",
                "inputs": ["observable_communication", "assessed", "@na"],
                },
            ],
            "output": "decision",
        },
    ),
    (
        "Resolution and Follow-Through",
        "Yes if the desk verifies resolution before closing, or if an open issue has a "
        "concrete next action, a named owner or team, and an update time or window, with a "
        "clear handoff when work transfers. No if judgeable follow-through lacks those "
        "elements. N/A for tests, system-only records, or no judgeable follow-through.",
        {
            "nodes": [
                {
                    "id": "observable_follow_through",
                    "kind": "question",
                    "question": "Can closure, follow-up, or a handoff by the desk be assessed on a real issue or request?",
                    "context": (
                        "Do not count test cleanup. An actual handoff or ending with no defined plan can be "
                        "judged as poor handling. Do not expect a final plan in a clearly incomplete excerpt "
                        "that ends before the desk has a chance to set one."
                    ),
                    "demo_terms": "requester, opened by, production monitoring, service request",
                },
                {
                    "id": "owned_action",
                    "kind": "question",
                    "question": "If the issue remains open, is there a concrete next action, an identified owner, and a clear update time or window?",
                    "context": (
                        "All three elements must describe the same plan. When work transfers, the receiving "
                        "person or team needs enough context to know what to do next. The desk need not "
                        "promise a fix by the update time."
                    ),
                    "non_examples": "'Someone from IT should look'; 'assigned to Desktop Support' with no action or update window.",
                    "demo_terms": "i'll update, will update, i'll post, next update, within one hour",
                },
                {
                    "id": "verified_closure",
                    "kind": "question",
                    "question": "Does the desk verify that the issue is resolved or the request fulfilled before closing?",
                    "context": (
                        "Verification can be a requester confirmation, a documented successful test, "
                        "or evidence that the request was fulfilled. It must address the original issue "
                        "or request. A Closed status or 'should work now' is not verification."
                    ),
                    "demo_terms": "verified with, tested successfully, confirmed restored, confirms wireless sharing is working",
                },
                {
                    "id": "action_or_closure",
                    "kind": "or",
                    "inputs": ["owned_action", "verified_closure"],
                },
                {
                    "id": "decision",
                    "kind": "ifthen",
                "inputs": ["observable_follow_through", "action_or_closure", "@na"],
                },
            ],
            "output": "decision",
        },
    ),
)

DOCUMENTS = (
    (
        "Warehouse label queue stalls",
        """Subject: Dock 2 label jobs stuck in queue
Ticket: HD-4186 | Site: Ashwood warehouse | Opened by: Lina Mora, shipping

Requester, 09:07: I sent six cartons to the Dock 2 printer, ZD-42. The jobs show 'Printing' on the packing PC, but no labels come out. The printer display says Ready. I tried a one-label test from the next packing station and it sat in the same queue.
Helpdesk, Mateo, 09:14: Are packages moving out of the other dock? Also, please don't delete the jobs yet; I want to compare the job IDs with the spool log.
Requester, 09:20: The other dock can still print. Only the two stations feeding this queue are blocked. We can move today's cartons over there, but that station already has its own pallet run. The courier pickup cutoff is 11:30, and the first twelve cartons need labels before then.
Helpdesk, Mateo, 09:26: I'm taking the queue. I'll capture the spool log and test one job with you before clearing anything. Please use the other dock for the first cartons if you can. I'll update you by 10:15 even if the test label doesn't print.""",
        (
            (
                "yes",
                "Mateo checks whether shipping can continue elsewhere, preserves jobs for diagnosis, "
                "and starts with one test before clearing the queue. That is proportionate to the limited outage.",
            ),
            (
                "yes",
                "Mateo explains why the jobs should stay in the queue, offers Lina a practical "
                "workaround for the first cartons, and sets expectations even if the test fails.",
            ),
            (
                "yes",
                "Mateo takes ownership, specifies capturing the log and testing one job with Lina, "
                "and commits to a ticket update by 10:15 regardless of the result.",
            ),
        ),
    ),
    (
        "Returns team access call",
        """Subject: Access issue from the returns desk
Ticket: HD-4210 | Intake: phone | Requester: Theo Bell, returns

Requester, 13:02: Can you help us get in? We're covering returns for the south store today and it's not working. There are three of us waiting on the same thing.
Helpdesk, Iris, 13:07: Which application or link did you try? If you saw a message, please read it back or attach an image without customer details.
Requester, 13:11: I don't have the name. The supervisor usually opens it from a bookmark and left instructions to call you if we got stuck. My two colleagues say they're blocked too; I haven't seen what happened on their screens. We can still take returns at the counter but can't finalize the exceptions logged for the south store. Finance closes today's batch at 4 p.m. and needs those exceptions entered before then.
Helpdesk, Iris, 13:18: If you don't even know which program it is, there's not much we can do. The note on the rotation sheet might be for a different desk.
Internal, 13:21: Could be an expired role. Someone with access to the entitlement list should take a look. Leaving in general intake for now.""",
        (
            (
                "no",
                "Iris asks useful questions about the application and error, but after hearing "
                "about the 4 p.m. cutoff the desk leaves the ticket in general intake with no plan to "
                "identify the application or connect the requester with the appropriate team.",
            ),
            (
                "no",
                "Iris asks for useful evidence at first, but 'if you don't even know' blames the "
                "requester and the reply gives no usable status or expectation after the deadline is raised.",
            ),
            (
                "no",
                "The note suggests that someone inspect entitlements, but nobody takes or receives "
                "ownership and there is no timing or update commitment for that work.",
            ),
        ),
    ),
    (
        "Wireless display in Cedar 3",
        """Subject: Cedar 3 display stays on the welcome screen
Ticket: HD-4229 | Building: Marlow Center | Requester: Sasha Leung

Requester, 10:48: When I choose Cedar 3 from the wireless display menu on my laptop, the laptop says Connected, but the room display stays on the welcome screen. I unplugged the HDMI cable because I thought it was overriding wireless. The display didn't change.
Helpdesk, Rowan, 11:03: Has this happened on another laptop or in another room? Is there a meeting coming up that we should work around?
Requester, 11:09: I only tried Cedar 3 with my laptop. The remote is on the credenza, next to the room phone. I can leave the room unlocked.
Internal, Rowan, 11:35: The room display was set to the signage input. I selected the wireless receiver and watched a test slide appear on the wall. Settings stayed on the same input when the display woke from standby.
Requester, 11:47: Reconnected with my laptop and shared my slides twice. They showed both times. Nothing else needed from me.
Helpdesk, Rowan, 11:50: Thanks for checking on your laptop, Sasha. The display was set to the signage feed instead of the wireless receiver. Your test confirms wireless sharing is working again, so I'm closing the ticket.""",
        (
            (
                "yes",
                "Rowan checks whether other devices or rooms are affected and asks about meeting "
                "urgency. A local input check is a prompt, low-risk response even without a meeting time.",
            ),
            (
                "yes",
                "Rowan gives Sasha a clear explanation of the input change, thanks her for "
                "retesting, and says why the ticket is being closed.",
            ),
            (
                "yes",
                "Rowan verifies the display with a test slide, then waits for Sasha to reproduce "
                "success twice on the original laptop before closing.",
            ),
        ),
    ),
    (
        "Extra laptop for training check-in",
        """Subject: Spare laptop for training-room check-in
Ticket: SR-904 | Type: service request | Requester: Priti Das, People Operations

Requester, 08:34: Please set up a pooled laptop for the reception table outside the training room. The facilitator needs to open the attendance page in a browser and connect to guest Wi-Fi. It should be ready to use without borrowing a trainer's own machine.
Helpdesk, Devon, 09:02: Will a standard spare work? Do you need a named sign-in or any software beyond the browser? When is your next session?
Requester, 09:37: A standard spare is fine. The facilitator signs in to the attendance page with their own account, and no other software is needed. The request is only for that one reception table. We can keep using the sign-in sheet and enter it later, so there is no deadline. Please don't buy a new machine for this.
Helpdesk, Devon, 09:52: Thanks for confirming a standard spare is enough. No equipment has been reserved yet, so please keep using the sign-in sheet for now. We haven't placed a purchase order.
Internal, Devon, 10:05: A spare in cabinet B might work, but its battery hasn't been checked. Desktop Support usually handles setup unless Training Services already has a loaner pool. I'll leave it with the service desk while we figure out where it belongs.""",
        (
            (
                "no",
                "Devon clarifies setup and urgency, but stops at guessing which team handles spares. "
                "A low-priority route would be reasonable; leaving it in the same queue without a decision is not.",
            ),
            (
                "yes",
                "Devon acknowledges that a standard spare will do, clearly says nothing is reserved "
                "or ordered, and tells Priti to keep using the sign-in sheet for now.",
            ),
            (
                "no",
                "The battery check and possible loaner are ideas, not an assigned plan. Leaving the "
                "ticket at the service desk does not identify who will act or when.",
            ),
        ),
    ),
    (
        "Partial overnight archive alert",
        """Subject: Archive notification received without event details
Ticket: HD-4273 | Source: production monitoring | Opened by: overnight duty desk

Notification relay, 02:16: Archive run needs attention. Event details unavailable. Reference: ARC-77C1. Source tenant: Retail Operations.
Helpdesk, Sam, 02:22: We normally get the affected job and a line of output in this email. Neither came through. I found ARC-77C1 in the runtime monitor, but the row only links to a restricted log.
Internal, on-call coordinator, 02:29: ARC-77C1 is a live archive event, not the relay's nightly test. The monitor dropped the event payload. Retail Operations has several feeds, and the reference alone doesn't say which feed raised the alert or whether the job stopped.
Helpdesk, Sam, 02:34: No store has phoned yet, and I don't see any missing files reported in the overnight queue. Platform on-call, please check which job ARC-77C1 refers to and whether it actually stopped. I haven't told the business that a backup failed.
Internal, Mei, platform on-call, 02:38: I own triage. I'll look up ARC-77C1 in the restricted log and post the affected job and its last recorded status by 03:15. If the log is unavailable, I'll post that by the same time.""",
        (
            (
                "yes",
                "The desk checks that the event is live, distinguishes unknown impact from a confirmed "
                "backup failure, and promptly routes the reference to on-call staff with log access.",
            ),
            (
                "yes",
                "Sam explains exactly what is missing and avoids announcing an unconfirmed backup "
                "failure. Mei tells the internal audience what she will report even if the log is unavailable.",
            ),
            (
                "yes",
                "Platform on-call engineer Mei owns the log lookup and commits to reporting the "
                "job and status, or the inability to read the log, by 03:15.",
            ),
        ),
    ),
    (
        "Sandbox mail-rule replay",
        """Subject: [QA replay] Night queue routing check
Ticket: QA-117 | Environment: sandbox | Created by: mail simulator

Simulator, 16:00: A sample request from Sample Branch was sent to qa-helpdesk for the mail-rule replay. Payload includes an example lobby printer and a shipping cutoff before noon.
QA, Asha, 16:03: I can see QA-117 in the night queue while signed in as the test reviewer. The attachment is present but the preview opens in a second tab. I want to capture both screens before I run the replay again.
Helpdesk, Niko, 16:07: Is there a branch actually waiting for labels? That subject line looks like the one our warehouse uses.
QA, Asha, 16:08: No, this is a canned body. Sample Branch and the printer are dummy values from the training tenant; no production printer or service is attached. We were only checking where the mail rule puts the message.
Internal, Niko, 16:13: I removed the new-ticket marker from the sandbox queue. QA can keep the record for screenshots. Nothing was sent to the warehouse or to a production queue.""",
        (
            (
                "na",
                "Asha identifies the branch and printer as dummy values from a canned message. "
                "There is no real incident or request for the desk to triage.",
            ),
            (
                "na",
                "The exchanges are about reviewing a mail-rule replay. No communication about "
                "a real helpdesk issue or request is being assessed.",
            ),
            (
                "na",
                "Removing a sandbox marker and retaining screenshots are test administration, "
                "not follow-up on a real support issue or request.",
            ),
        ),
    ),
    (
        "Stocktake export at Hartwell Depot",
        """Subject: Inventory portal export downloads an empty file
Ticket: HD-4288 | Site: Hartwell Depot | Requester: Eris Young, inventory control

Requester, 14:12: On the Inventory Portal's Cycle Count page I selected aisle 18 and clicked Download. The CSV has headers but no rows. I can see twenty-seven items in the browser, and the on-screen total looks right. A count for aisle 17 just downloaded normally.
Helpdesk, Bea, 14:20: Is this blocking today's count? Please leave the current export in your downloads so we can compare it with a browser trace if we need to.
Requester, 14:24: Only aisle 18 is affected as far as I can tell. I've copied the counts into the sheet we're using to reconcile by hand. We can wait until next Wednesday, when we start the next round; today's counts can go through on paper.
Internal, Bea, 14:35: The application team might need the request ID from the browser. I moved the ticket to the Applications queue and added Eris's browser version.
Applications queue note, 14:51: Intake received. No engineer assigned yet. We'll review when capacity frees up.""",
        ((None, ""), (None, ""), (None, "")),
    ),
    (
        "Permission change for the events mailbox",
        """Subject: Add send-as access to the Events shared mailbox
Ticket: SR-918 | Type: service request | Requester: Noor Blake, venue operations

Requester, 09:18: Please give Camille Ortiz send-as access to the Events shared mailbox. She can already open it and read messages. She needs to reply from the Events address rather than leave her personal address in guest correspondence.
Helpdesk, Dario, 09:29: Does she need a personal mailbox license or just the permission on Events? Who can approve? Is anything waiting to go out?
Requester, 09:34: Just the Events mailbox permission. Lyle owns the mailbox and is copied on the request. There are two guest replies in Drafts, but I can send them today.
Mailbox owner, Lyle, 09:42: Approved for Camille. She'll eventually cover Fridays, but we have not picked her first solo shift.
Internal, Dario, 09:54: I'll add the permission after the 11 a.m. maintenance window and ask Camille to send a test message to the helpdesk. I'll update this ticket by 1 p.m. with the result or tell Noor what's still pending.
Requester, 09:58: Thanks. Please keep the two existing delegates as they are.""",
        ((None, ""), (None, ""), (None, "")),
    ),
)
