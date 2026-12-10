"""2.56: 🧭 Exchange Web Services – a simulated EWS mail program against the dashboard (IMAP is a fake like in test_eas)."""
import base64
import contextlib
import email
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from n8m import ews as W

from .test_eas import FakeMail, mail

PW = "chef-passwort-1"
AUTH = {"Authorization": "Basic " + base64.b64encode(f"chef@example.org:{PW}".encode()).decode()}
NS = {"s": W.NS_S, "m": W.NS_M, "t": W.NS_T}


@pytest.fixture
def ews(app_mod, monkeypatch):
    A = app_mod
    A.ctx.auth.set_superadmin("chef", PW)
    A.ctx.settings.update({"mail.enabled": True, "mail.domains": "example.org"}, "t")
    fm = FakeMail()
    sent = []
    changed = []
    monkeypatch.setattr(A, "_eas_mailbox", lambda addr: contextlib.nullcontext(fm))
    monkeypatch.setattr(A, "_eas_send", lambda sender, msg, rcpts: sent.append((sender, msg, rcpts)))
    monkeypatch.setattr(A, "_mail_users_changed", lambda *a, **k: changed.append(1))
    with TestClient(A.app) as c:
        c.A, c.fm, c.sent, c.changed = A, fm, sent, changed
        yield c


def soap(c, inner, path="/EWS/Exchange.asmx", status=200):
    body = (f'<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:soap="{W.NS_S}" xmlns:m="{W.NS_M}" xmlns:t="{W.NS_T}">'
            f'<soap:Header><t:RequestServerVersion Version="Exchange2013_SP1"/></soap:Header><soap:Body>{inner}</soap:Body></soap:Envelope>')
    r = c.post(path, content=body.encode(), headers={**AUTH, "Content-Type": "text/xml; charset=utf-8"})
    assert r.status_code == status, r.text
    return ET.fromstring(r.content)


def ok(root):
    codes = [e.text for e in root.iter(f"{{{W.NS_M}}}ResponseCode")]
    assert codes and all(x == "NoError" for x in codes), ET.tostring(root)[:2000]
    return root


def ids(root, tag="ItemId"):
    return [e.get("Id") for e in root.iter(f"{{{W.NS_T}}}{tag}")]


def sync(c, fid, state="", shape="IdOnly"):
    st = f"<m:SyncState>{state}</m:SyncState>" if state else ""
    return ok(soap(c, f'<m:SyncFolderItems><m:ItemShape><t:BaseShape>{shape}</t:BaseShape></m:ItemShape>'
                      f'<m:SyncFolderId><t:FolderId Id="{fid}"/></m:SyncFolderId>{st}<m:MaxChangesReturned>100</m:MaxChangesReturned>'
                      '</m:SyncFolderItems>'))


def inbox_id(c):
    r = ok(soap(c, '<m:GetFolder><m:FolderShape><t:BaseShape>Default</t:BaseShape></m:FolderShape>'
                   '<m:FolderIds><t:DistinguishedFolderId Id="inbox"/></m:FolderIds></m:GetFolder>'))
    return ids(r, "FolderId")[0]


def test_login_paths_and_unknown_operation(ews):
    assert ews.post("/EWS/Exchange.asmx", content=b"x").status_code == 401
    assert "Basic" in ews.post("/ews/exchange.asmx", content=b"x").headers["www-authenticate"]
    assert ews.get("/EWS/Exchange.asmx", headers=AUTH).status_code == 200
    r = soap(ews, "<m:GetUserPhoto/>", status=500)
    assert "ErrorInvalidRequest" in ET.tostring(r).decode()
    ews.A.ctx.settings.update({"mail.ews": False}, "t")
    assert ews.post("/EWS/Exchange.asmx", content=b"x", headers=AUTH).status_code == 404


def test_folders(ews):
    r = ok(soap(ews, '<m:FindFolder Traversal="Deep"><m:FolderShape><t:BaseShape>Default</t:BaseShape></m:FolderShape>'
                     '<m:ParentFolderIds><t:DistinguishedFolderId Id="msgfolderroot"/></m:ParentFolderIds></m:FindFolder>'))
    names = [e.text for e in r.iter(f"{{{W.NS_T}}}DisplayName")]
    assert {"Posteingang", "Gesendet", "Papierkorb", "Entwürfe", "Projekte"} <= set(names)
    ews.fm.put("INBOX", mail("Eins"))
    ews.fm.put("INBOX", mail("Zwei"), {"\\Seen"})
    r = soap(ews, '<m:GetFolder><m:FolderShape><t:BaseShape>Default</t:BaseShape></m:FolderShape>'
                  '<m:FolderIds><t:DistinguishedFolderId Id="inbox"/><t:DistinguishedFolderId Id="calendar"/></m:FolderIds></m:GetFolder>')
    assert r.find(".//t:TotalCount", NS).text == "2" and r.find(".//t:UnreadCount", NS).text == "1"
    assert "ErrorFolderNotFound" in ET.tostring(r).decode()      # calendar: not over EWS
    # create, rename, delete
    r = ok(soap(ews, '<m:CreateFolder><m:ParentFolderId><t:DistinguishedFolderId Id="inbox"/></m:ParentFolderId>'
                     '<m:Folders><t:Folder><t:DisplayName>Funk</t:DisplayName></t:Folder></m:Folders></m:CreateFolder>'))
    fid = ids(r, "FolderId")[0]
    assert "INBOX/Funk" in ews.fm.f
    ok(soap(ews, f'<m:UpdateFolder><m:FolderChanges><t:FolderChange><t:FolderId Id="{fid}"/><t:Updates><t:SetFolderField>'
                 '<t:FieldURI FieldURI="folder:DisplayName"/><t:Folder><t:DisplayName>Relais</t:DisplayName></t:Folder>'
                 '</t:SetFolderField></t:Updates></t:FolderChange></m:FolderChanges></m:UpdateFolder>'))
    assert "INBOX/Relais" in ews.fm.f and "INBOX/Funk" not in ews.fm.f
    ok(soap(ews, f'<m:DeleteFolder DeleteType="HardDelete"><m:FolderIds><t:FolderId Id="{fid}"/></m:FolderIds></m:DeleteFolder>'))
    assert "INBOX/Relais" not in ews.fm.f
    r = soap(ews, '<m:DeleteFolder DeleteType="HardDelete"><m:FolderIds><t:DistinguishedFolderId Id="inbox"/></m:FolderIds></m:DeleteFolder>')
    assert "ErrorDeleteDistinguishedFolder" in ET.tostring(r).decode()


def test_find_get_and_attachment(ews):
    for i in range(5):
        ews.fm.put("INBOX", mail(f"Nachricht {i}", att=(i == 4), html=(i == 4)))
    fid = inbox_id(ews)
    r = ok(soap(ews, '<m:FindItem Traversal="Shallow"><m:ItemShape><t:BaseShape>Default</t:BaseShape></m:ItemShape>'
                     '<m:IndexedPageItemView MaxEntriesReturned="2" Offset="0" BasePoint="Beginning"/>'
                     f'<m:ParentFolderIds><t:FolderId Id="{fid}"/></m:ParentFolderIds></m:FindItem>'))
    root = r.find(".//m:RootFolder", NS)
    assert root.get("TotalItemsInView") == "5" and root.get("IncludesLastItemInRange") == "false"
    subj = [e.text for e in r.iter(f"{{{W.NS_T}}}Subject")]
    assert subj == ["Nachricht 4", "Nachricht 3"]                       # newest first
    assert r.find(".//t:From/t:Mailbox/t:EmailAddress", NS).text == "max@example.net"
    first = ids(r)[0]
    # search
    r = ok(soap(ews, '<m:FindItem Traversal="Shallow"><m:ItemShape><t:BaseShape>IdOnly</t:BaseShape></m:ItemShape>'
                     '<m:Restriction><t:Contains ContainmentMode="Substring" ContainmentComparison="IgnoreCase">'
                     '<t:FieldURI FieldURI="item:Subject"/><t:Constant Value="Nachricht 2"/></t:Contains></m:Restriction>'
                     f'<m:ParentFolderIds><t:FolderId Id="{fid}"/></m:ParentFolderIds></m:FindItem>'))
    assert len(ids(r)) == 1
    r = ok(soap(ews, '<m:GetItem><m:ItemShape><t:BaseShape>Default</t:BaseShape><t:IncludeMimeContent>true</t:IncludeMimeContent>'
                     f'<t:BodyType>Best</t:BodyType></m:ItemShape><m:ItemIds><t:ItemId Id="{first}"/></m:ItemIds></m:GetItem>'))
    assert r.find(".//t:Body", NS).get("BodyType") == "HTML"
    mime = base64.b64decode(r.find(".//t:MimeContent", NS).text)
    assert email.message_from_bytes(mime)["Subject"] == "Nachricht 4"
    assert r.find(".//t:HasAttachments", NS).text == "true"
    att = r.find(".//t:FileAttachment/t:AttachmentId", NS).get("Id")
    assert r.find(".//t:FileAttachment/t:Name", NS).text == "plan.pdf"
    r = ok(soap(ews, f'<m:GetAttachment><m:AttachmentIds><t:AttachmentId Id="{att}"/></m:AttachmentIds></m:GetAttachment>'))
    assert base64.b64decode(r.find(".//t:Content", NS).text) == b"PDFDATA" * 10
    r = soap(ews, '<m:GetItem><m:ItemShape><t:BaseShape>IdOnly</t:BaseShape></m:ItemShape>'
                  '<m:ItemIds><t:ItemId Id="kaputt!"/></m:ItemIds></m:GetItem>')
    assert "ErrorInvalidIdMalformed" in ET.tostring(r).decode()


def test_sync_items_and_changes(ews):
    a = ews.fm.put("INBOX", mail("A"))
    ews.fm.put("INBOX", mail("B"))
    fid = inbox_id(ews)
    r = sync(ews, fid)
    st = r.find(".//m:SyncState", NS).text
    assert len(r.findall(".//t:Create", NS)) == 2
    assert len(sync(ews, fid, st).findall(".//t:Changes/*", NS)) == 0
    iid = W.item_id(fid, str(a))
    ok(soap(ews, f'<m:UpdateItem ConflictResolution="AutoResolve" MessageDisposition="SaveOnly"><m:ItemChanges><t:ItemChange>'
                 f'<t:ItemId Id="{iid}"/><t:Updates><t:SetItemField><t:FieldURI FieldURI="message:IsRead"/>'
                 '<t:Message><t:IsRead>true</t:IsRead></t:Message></t:SetItemField></t:Updates></t:ItemChange></m:ItemChanges></m:UpdateItem>'))
    assert "\\Seen" in ews.fm.f["INBOX"]["msgs"][a][1]
    r = sync(ews, fid, st)
    assert r.find(".//t:ReadFlagChange/t:IsRead", NS).text == "true"
    st = r.find(".//m:SyncState", NS).text
    ews.fm.put("INBOX", mail("C"))
    ok(soap(ews, f'<m:DeleteItem DeleteType="MoveToDeletedItems"><m:ItemIds><t:ItemId Id="{iid}"/></m:ItemIds></m:DeleteItem>'))
    assert a not in ews.fm.f["INBOX"]["msgs"] and len(ews.fm.f["Trash"]["msgs"]) == 1
    r = sync(ews, fid, st, shape="Default")
    assert len(r.findall(".//t:Delete", NS)) == 1 and r.find(".//t:Create/t:Message/t:Subject", NS).text == "C"
    r = soap(ews, f'<m:SyncFolderItems><m:ItemShape><t:BaseShape>IdOnly</t:BaseShape></m:ItemShape><m:SyncFolderId><t:FolderId Id="{fid}"/>'
                  '</m:SyncFolderId><m:SyncState>gibtsnicht</m:SyncState><m:MaxChangesReturned>5</m:MaxChangesReturned></m:SyncFolderItems>')
    assert "ErrorInvalidSyncStateData" in ET.tostring(r).decode()
    r = ok(soap(ews, '<m:SyncFolderHierarchy><m:FolderShape><t:BaseShape>AllProperties</t:BaseShape></m:FolderShape></m:SyncFolderHierarchy>'))
    hst = r.find(".//m:SyncState", NS).text
    assert len(r.findall(".//t:Create", NS)) == 6
    ews.fm.create("Archiv")
    r = ok(soap(ews, f'<m:SyncFolderHierarchy><m:FolderShape><t:BaseShape>AllProperties</t:BaseShape></m:FolderShape>'
                     f'<m:SyncState>{hst}</m:SyncState></m:SyncFolderHierarchy>'))
    assert [e.text for e in r.findall(".//t:Create/t:Folder/t:DisplayName", NS)] == ["Archiv"]


def test_send_drafts_move_copy(ews):
    ok(soap(ews, '<m:CreateItem MessageDisposition="SendAndSaveCopy"><m:SavedItemFolderId><t:DistinguishedFolderId Id="sentitems"/>'
                 '</m:SavedItemFolderId><m:Items><t:Message><t:Subject>Treffen</t:Subject><t:Body BodyType="HTML">&lt;p&gt;Hallo &lt;b&gt;Max&lt;/b&gt;&lt;/p&gt;</t:Body>'
                 '<t:ToRecipients><t:Mailbox><t:EmailAddress>max@example.net</t:EmailAddress></t:Mailbox></t:ToRecipients>'
                 '</t:Message></m:Items></m:CreateItem>'))
    sender, msg, rcpts = ews.sent[-1]
    assert sender == "chef@example.org" and rcpts == ["max@example.net"] and msg["Subject"] == "Treffen"
    assert len(ews.fm.f["Sent"]["msgs"]) == 1
    # draft → attachment → send
    r = ok(soap(ews, '<m:CreateItem MessageDisposition="SaveOnly"><m:Items><t:Message><t:Subject>Entwurf</t:Subject>'
                     '<t:Body BodyType="Text">Text</t:Body><t:ToRecipients><t:Mailbox><t:EmailAddress>eva@example.net</t:EmailAddress>'
                     '</t:Mailbox></t:ToRecipients></t:Message></m:Items></m:CreateItem>'))
    draft = ids(r)[0]
    assert len(ews.fm.f["Drafts"]["msgs"]) == 1
    r = ok(soap(ews, f'<m:CreateAttachment><m:ParentItemId Id="{draft}"/><m:Attachments><t:FileAttachment><t:Name>log.txt</t:Name>'
                     f'<t:ContentType>text/plain</t:ContentType><t:Content>{base64.b64encode(b"QSO-Log").decode()}</t:Content>'
                     '</t:FileAttachment></m:Attachments></m:CreateAttachment>'))
    draft = r.find(".//t:AttachmentId", NS).get("RootItemId")
    ok(soap(ews, f'<m:SendItem SaveItemToFolder="true"><m:ItemIds><t:ItemId Id="{draft}"/></m:ItemIds></m:SendItem>'))
    sender, msg, rcpts = ews.sent[-1]
    assert rcpts == ["eva@example.net"] and [p.get_filename() for p in msg.iter_attachments()] == ["log.txt"]
    assert not ews.fm.f["Drafts"]["msgs"]
    # move and copy
    u = ews.fm.put("INBOX", mail("Verschieben"))
    fid = inbox_id(ews)
    r = ok(soap(ews, '<m:FindFolder Traversal="Shallow"><m:FolderShape><t:BaseShape>Default</t:BaseShape></m:FolderShape>'
                     '<m:ParentFolderIds><t:DistinguishedFolderId Id="msgfolderroot"/></m:ParentFolderIds></m:FindFolder>'))
    proj = next(f.find("t:FolderId", NS).get("Id") for f in r.iter(f"{{{W.NS_T}}}Folder") if f.find("t:DisplayName", NS).text == "Projekte")
    ok(soap(ews, f'<m:CopyItem><m:ToFolderId><t:FolderId Id="{proj}"/></m:ToFolderId><m:ItemIds><t:ItemId Id="{W.item_id(fid, str(u))}"/>'
                 '</m:ItemIds></m:CopyItem>'))
    assert len(ews.fm.f["Projekte"]["msgs"]) == 1 and u in ews.fm.f["INBOX"]["msgs"]
    r = ok(soap(ews, f'<m:MoveItem><m:ToFolderId><t:FolderId Id="{proj}"/></m:ToFolderId><m:ItemIds><t:ItemId Id="{W.item_id(fid, str(u))}"/>'
                     '</m:ItemIds></m:MoveItem>'))
    assert len(ews.fm.f["Projekte"]["msgs"]) == 2 and u not in ews.fm.f["INBOX"]["msgs"] and ids(r)
    # sending limits and bad recipients come back as errors
    r = soap(ews, '<m:CreateItem MessageDisposition="SendOnly"><m:Items><t:Message><t:Subject>x</t:Subject></t:Message></m:Items></m:CreateItem>')
    assert "ErrorInvalidRecipients" in ET.tostring(r).decode()


def test_oof_and_rules(ews):
    r = ok(soap(ews, '<m:GetUserOofSettingsRequest><t:Mailbox><t:Address>chef@example.org</t:Address></t:Mailbox></m:GetUserOofSettingsRequest>'))
    assert r.find(".//t:OofState", NS).text == "Disabled"
    ok(soap(ews, '<m:SetUserOofSettingsRequest><t:Mailbox><t:Address>chef@example.org</t:Address></t:Mailbox><t:UserOofSettings>'
                 '<t:OofState>Scheduled</t:OofState><t:ExternalAudience>Known</t:ExternalAudience>'
                 '<t:Duration><t:StartTime>2026-12-20T08:00:00Z</t:StartTime><t:EndTime>2027-01-03T18:00:00Z</t:EndTime></t:Duration>'
                 '<t:InternalReply><t:Message>&lt;html&gt;&lt;body&gt;Bin im Urlaub&lt;br&gt;Gruß&lt;/body&gt;&lt;/html&gt;</t:Message></t:InternalReply>'
                 '<t:ExternalReply><t:Message>Abwesend</t:Message></t:ExternalReply></t:UserOofSettings></m:SetUserOofSettingsRequest>'))
    assert ews.changed
    from n8m import mailrules
    uid = ews.A.ctx.db.q("SELECT id FROM users WHERE username='chef'")[0]["id"]
    o = mailrules.oof_get(ews.A.ctx.db, uid)
    assert o["state"] == 2 and o["external_mode"] == 1 and o["internal"] == "Bin im Urlaub\nGruß"
    r = ok(soap(ews, '<m:GetUserOofSettingsRequest><t:Mailbox><t:Address>chef@example.org</t:Address></t:Mailbox></m:GetUserOofSettingsRequest>'))
    assert r.find(".//t:OofState", NS).text == "Scheduled" and r.find(".//t:StartTime", NS).text == "2026-12-20T08:00:00Z"
    r = soap(ews, '<m:GetUserOofSettingsRequest><t:Mailbox><t:Address>fremd@example.org</t:Address></t:Mailbox></m:GetUserOofSettingsRequest>')
    assert "ErrorAccessDenied" in ET.tostring(r).decode()
    # rules
    r = ok(soap(ews, '<m:FindFolder Traversal="Shallow"><m:FolderShape><t:BaseShape>Default</t:BaseShape></m:FolderShape>'
                     '<m:ParentFolderIds><t:DistinguishedFolderId Id="msgfolderroot"/></m:ParentFolderIds></m:FindFolder>'))
    proj = next(f.find("t:FolderId", NS).get("Id") for f in r.iter(f"{{{W.NS_T}}}Folder") if f.find("t:DisplayName", NS).text == "Projekte")
    ok(soap(ews, '<m:UpdateInboxRules><m:RemoveOutlookRuleBlob>true</m:RemoveOutlookRuleBlob><m:Operations><t:CreateRuleOperation><t:Rule>'
                 '<t:DisplayName>Newsletter</t:DisplayName><t:Priority>1</t:Priority><t:IsEnabled>true</t:IsEnabled>'
                 '<t:Conditions><t:ContainsSubjectStrings><t:String>Newsletter</t:String><t:String>Rundbrief</t:String></t:ContainsSubjectStrings></t:Conditions>'
                 f'<t:Actions><t:MoveToFolder><t:FolderId Id="{proj}"/></t:MoveToFolder><t:MarkAsRead>true</t:MarkAsRead>'
                 '<t:StopProcessingRules>true</t:StopProcessingRules></t:Actions></t:Rule></t:CreateRuleOperation></m:Operations></m:UpdateInboxRules>'))
    rules = mailrules.rules_get(ews.A.ctx.db, uid)
    assert rules[0]["match"] == "any" and [c["value"] for c in rules[0]["conditions"]] == ["Newsletter", "Rundbrief"]
    assert {"type": "move", "arg": "Projekte"} in rules[0]["actions"] and rules[0]["stop"]
    r = ok(soap(ews, '<m:GetInboxRules><m:MailboxSmtpAddress>chef@example.org</m:MailboxSmtpAddress></m:GetInboxRules>'))
    assert r.find(".//t:Rule/t:IsNotSupported", NS).text == "false"
    assert [e.text for e in r.findall(".//t:ContainsSubjectStrings/t:String", NS)] == ["Newsletter", "Rundbrief"]
    assert r.find(".//t:MoveToFolder/t:FolderId", NS).get("Id") == proj
    rid = r.find(".//t:RuleId", NS).text
    # unsupported → error, nothing changed
    r = soap(ews, '<m:UpdateInboxRules><m:Operations><t:CreateRuleOperation><t:Rule><t:DisplayName>X</t:DisplayName><t:IsEnabled>true</t:IsEnabled>'
                  '<t:Conditions><t:HasAttachments>true</t:HasAttachments></t:Conditions><t:Actions><t:Delete>true</t:Delete></t:Actions>'
                  '</t:Rule></t:CreateRuleOperation></m:Operations></m:UpdateInboxRules>')
    assert "UnsupportedRule" in ET.tostring(r).decode() and len(mailrules.rules_get(ews.A.ctx.db, uid)) == 1
    ok(soap(ews, f'<m:UpdateInboxRules><m:Operations><t:DeleteRuleOperation><t:RuleId>{rid}</t:RuleId></t:DeleteRuleOperation>'
                 '</m:Operations></m:UpdateInboxRules>'))
    assert mailrules.rules_get(ews.A.ctx.db, uid) == []


def test_events_names_and_autodiscover(ews):
    fid = inbox_id(ews)
    r = ok(soap(ews, f'<m:Subscribe><m:PullSubscriptionRequest><t:FolderIds><t:FolderId Id="{fid}"/></t:FolderIds>'
                     '<t:EventTypes><t:EventType>NewMailEvent</t:EventType></t:EventTypes><t:Timeout>10</t:Timeout>'
                     '</m:PullSubscriptionRequest></m:Subscribe>'))
    sid, wm = r.find(".//m:SubscriptionId", NS).text, r.find(".//m:Watermark", NS).text
    ev = f'<m:GetEvents><m:SubscriptionId>{sid}</m:SubscriptionId><m:Watermark>{wm}</m:Watermark></m:GetEvents>'
    assert ok(soap(ews, ev)).find(".//t:StatusEvent", NS) is not None
    ews.fm.put("INBOX", mail("Neu"))
    r = ok(soap(ews, ev))
    assert r.find(".//t:ModifiedEvent/t:FolderId", NS).get("Id") == fid
    assert ok(soap(ews, ev)).find(".//t:StatusEvent", NS) is not None
    ok(soap(ews, f'<m:Unsubscribe><m:SubscriptionId>{sid}</m:SubscriptionId></m:Unsubscribe>'))
    r = ok(soap(ews, '<m:ResolveNames ReturnFullContactData="true"><m:UnresolvedEntry>chef</m:UnresolvedEntry></m:ResolveNames>'))
    assert r.find(".//t:Mailbox/t:EmailAddress", NS).text == "chef@example.org"
    # Autodiscover: JSON v2 and SOAP (GetUserSettings)
    j = ews.get("/autodiscover/autodiscover.json/v1.0/chef@example.org?Protocol=EWS").json()
    assert j["Protocol"] == "EWS" and j["Url"].endswith("/EWS/Exchange.asmx")
    body = (f'<soap:Envelope xmlns:soap="{W.NS_S}" xmlns:a="{W.NS_AD}"><soap:Body><a:GetUserSettingsRequestMessage><a:Request><a:Users>'
            '<a:User><a:Mailbox>chef@example.org</a:Mailbox></a:User><a:User><a:Mailbox>fremd@example.org</a:Mailbox></a:User></a:Users>'
            '<a:RequestedSettings><a:Setting>ExternalEwsUrl</a:Setting><a:Setting>UserDisplayName</a:Setting></a:RequestedSettings>'
            '</a:Request></a:GetUserSettingsRequestMessage></soap:Body></soap:Envelope>')
    assert ews.post("/autodiscover/autodiscover.svc", content=body.encode()).status_code == 401
    r = ews.post("/Autodiscover/Autodiscover.svc", content=body.encode(), headers=AUTH)
    assert r.status_code == 200
    x = ET.fromstring(r.content)
    vals = [e.text for e in x.iter(f"{{{W.NS_AD}}}Value")]
    assert any(v.endswith("/EWS/Exchange.asmx") for v in vals) and len(vals) == 2
    assert [e.text for e in x.iter(f"{{{W.NS_AD}}}ErrorCode")][-2:] == ["NoError", "InvalidUser"] or "InvalidUser" in r.text
