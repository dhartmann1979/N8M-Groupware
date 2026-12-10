"""WBXML for Exchange ActiveSync (MS-ASWBXML) – encode and decode, with the code pages of EAS 2.5 … 14.1.

A document is a tree of ``Node``: a tag ``"Page:Name"`` (e.g. ``"AirSync:Sync"``), children and/or a text (``str``) or opaque
data (``bytes``). Standard library only.

    doc = Node("FolderHierarchy:FolderSync", [Node("FolderHierarchy:Status", text="1")])
    raw = encode(doc); decode(raw) == doc
"""
from __future__ import annotations

from typing import Dict, Iterator, List, Optional, Tuple, Union

SWITCH_PAGE, END, STR_I, OPAQUE = 0x00, 0x01, 0x03, 0xC3
HEADER = bytes([0x03, 0x01, 0x6A, 0x00])           # WBXML 1.3, unknown public id, UTF-8, no string table


def _p(*names: str) -> Dict[int, str]:
    return {0x05 + i: n for i, n in enumerate(names) if n}


PAGES: Dict[int, Tuple[str, Dict[int, str]]] = {
    0: ("AirSync", _p("Sync", "Responses", "Add", "Change", "Delete", "Fetch", "SyncKey", "ClientId", "ServerId", "Status",
                      "Collection", "Class", "Version", "CollectionId", "GetChanges", "MoreAvailable", "WindowSize", "Commands",
                      "Options", "FilterType", "Truncation", "RtfTruncation", "Conflict", "Collections", "ApplicationData",
                      "DeletesAsMoves", "NotifyGUID", "Supported", "SoftDelete", "MIMESupport", "MIMETruncation", "Wait", "Limit",
                      "Partial", "ConversationMode", "MaxItems", "HeartbeatInterval")),
    1: ("Contacts", _p("Anniversary", "AssistantName", "AssistantPhoneNumber", "Birthday", "Body", "BodySize", "BodyTruncated",
                       "Business2PhoneNumber", "BusinessCity", "BusinessCountry", "BusinessPostalCode", "BusinessState",
                       "BusinessStreet", "BusinessFaxNumber", "BusinessPhoneNumber", "CarPhoneNumber", "Categories", "Category",
                       "Children", "Child", "CompanyName", "Department", "Email1Address", "Email2Address", "Email3Address",
                       "FileAs", "FirstName", "Home2PhoneNumber", "HomeCity", "HomeCountry", "HomePostalCode", "HomeState",
                       "HomeStreet", "HomeFaxNumber", "HomePhoneNumber", "JobTitle", "LastName", "MiddleName",
                       "MobilePhoneNumber", "OfficeLocation", "OtherCity", "OtherCountry", "OtherPostalCode", "OtherState",
                       "OtherStreet", "PagerNumber", "RadioPhoneNumber", "Spouse", "Suffix", "Title", "WebPage",
                       "YomiCompanyName", "YomiFirstName", "YomiLastName", "CompressedRTF", "Picture", "Alias", "WeightedRank")),
    2: ("Email", _p("Attachment", "Attachments", "AttName", "AttSize", "Att0Id", "AttMethod", "AttRemoved", "Body", "BodySize",
                    "BodyTruncated", "DateReceived", "DisplayName", "DisplayTo", "Importance", "MessageClass", "Subject", "Read",
                    "To", "Cc", "From", "ReplyTo", "AllDayEvent", "Categories", "Category", "DTStamp", "EndTime",
                    "InstanceType", "BusyStatus", "Location", "MeetingRequest", "Organizer", "RecurrenceId", "Reminder",
                    "ResponseRequested", "Recurrences", "Recurrence", "Recurrence_Type", "Recurrence_Until",
                    "Recurrence_Occurrences", "Recurrence_Interval", "Recurrence_DayOfWeek", "Recurrence_DayOfMonth",
                    "Recurrence_WeekOfMonth", "Recurrence_MonthOfYear", "StartTime", "Sensitivity", "TimeZone", "GlobalObjId",
                    "ThreadTopic", "MIMEData", "MIMETruncated", "MIMESize", "InternetCPID", "Flag", "FlagStatus",
                    "ContentClass", "FlagType", "CompleteTime", "DisallowNewTimeProposal")),
    3: ("AirNotify", {}),
    4: ("Calendar", _p("TimeZone", "AllDayEvent", "Attendees", "Attendee", "Email", "Name", "Body", "BodyTruncated",
                       "BusyStatus", "Categories", "Category", "CompressedRTF", "DtStamp", "EndTime", "Exception", "Exceptions",
                       "Deleted", "ExceptionStartTime", "Location", "MeetingStatus", "OrganizerEmail", "OrganizerName",
                       "Recurrence", "Type", "Until", "Occurrences", "Interval", "DayOfWeek", "DayOfMonth", "WeekOfMonth",
                       "MonthOfYear", "Reminder", "Sensitivity", "Subject", "StartTime", "UID", "AttendeeStatus",
                       "AttendeeType", "Attachment", "Attachments", "AttName", "AttSize", "AttOid", "AttMethod", "AttRemoved",
                       "DisplayName", "DisallowNewTimeProposal", "ResponseRequested", "AppointmentReplyTime", "ResponseType",
                       "CalendarType", "IsLeapMonth", "FirstDayOfWeek", "OnlineMeetingConfLink", "OnlineMeetingExternalLink")),
    5: ("Move", _p("MoveItems", "Move", "SrcMsgId", "SrcFldId", "DstFldId", "Response", "Status", "DstMsgId")),
    6: ("GetItemEstimate", _p("GetItemEstimate", "Version", "Collections", "Collection", "Class", "CollectionId", "DateTime",
                              "Estimate", "Response", "Status")),
    7: ("FolderHierarchy", _p("Folders", "Folder", "DisplayName", "ServerId", "ParentId", "Type", "Response", "Status",
                              "ContentClass", "Changes", "Add", "Delete", "Update", "SyncKey", "FolderCreate", "FolderDelete",
                              "FolderUpdate", "FolderSync", "Count", "Version")),
    8: ("MeetingResponse", _p("CalendarId", "CollectionId", "MeetingResponse", "RequestId", "Request", "Result", "Status",
                              "UserResponse", "Version", "InstanceId")),
    9: ("Tasks", _p("Body", "BodySize", "BodyTruncated", "Categories", "Category", "Complete", "DateCompleted", "DueDate",
                    "UtcDueDate", "Importance", "Recurrence", "Type", "Start", "Until", "Occurrences", "Interval", "DayOfMonth",
                    "DayOfWeek", "WeekOfMonth", "MonthOfYear", "Regenerate", "DeadOccur", "ReminderSet", "ReminderTime",
                    "Sensitivity", "StartDate", "UtcStartDate", "Subject", "CompressedRTF", "OrdinalDate", "SubOrdinalDate",
                    "CalendarType", "IsLeapMonth", "FirstDayOfWeek")),
    10: ("ResolveRecipients", _p("ResolveRecipients", "Response", "Status", "Type", "Recipient", "DisplayName", "EmailAddress",
                                 "Certificates", "Certificate", "MiniCertificate", "Options", "To", "CertificateRetrieval",
                                 "RecipientCount", "MaxCertificates", "MaxAmbiguousRecipients", "CertificateCount",
                                 "Availability", "StartTime", "EndTime", "MergedFreeBusy", "Picture", "MaxSize", "Data",
                                 "MaxPictures")),
    11: ("ValidateCert", _p("ValidateCert", "Certificates", "Certificate", "CertificateChain", "CheckCRL", "Status")),
    12: ("Contacts2", _p("CustomerId", "GovernmentId", "IMAddress", "IMAddress2", "IMAddress3", "ManagerName",
                         "CompanyMainPhone", "AccountName", "NickName", "MMS")),
    13: ("Ping", _p("Ping", "AutdState", "Status", "HeartbeatInterval", "Folders", "Folder", "Id", "Class", "MaxFolders")),
    14: ("Provision", _p("Provision", "Policies", "Policy", "PolicyType", "PolicyKey", "Data", "Status", "RemoteWipe",
                         "EASProvisionDoc", "DevicePasswordEnabled", "AlphanumericDevicePasswordRequired",
                         "DeviceEncryptionEnabled", "PasswordRecoveryEnabled", "DocumentBrowseEnabled", "AttachmentsEnabled",
                         "MinDevicePasswordLength", "MaxInactivityTimeDeviceLock", "MaxDevicePasswordFailedAttempts",
                         "MaxAttachmentSize", "AllowSimpleDevicePassword", "DevicePasswordExpiration", "DevicePasswordHistory",
                         "AllowStorageCard", "AllowCamera", "RequireDeviceEncryption", "AllowUnsignedApplications",
                         "AllowUnsignedInstallationPackages", "MinDevicePasswordComplexCharacters", "AllowWiFi",
                         "AllowTextMessaging", "AllowPOPIMAPEmail", "AllowBluetooth", "AllowIrDA", "RequireManualSyncWhenRoaming",
                         "AllowDesktopSync", "MaxCalendarAgeFilter", "AllowHTMLEmail", "MaxEmailAgeFilter",
                         "MaxEmailBodyTruncationSize", "MaxEmailHTMLBodyTruncationSize", "RequireSignedSMIMEMessages",
                         "RequireEncryptedSMIMEMessages", "RequireSignedSMIMEAlgorithm", "RequireEncryptionSMIMEAlgorithm",
                         "AllowSMIMEEncryptionAlgorithmNegotiation", "AllowSMIMESoftCerts", "AllowBrowser", "AllowConsumerEmail",
                         "AllowRemoteDesktop", "AllowInternetSharing", "UnapprovedInROMApplicationList", "ApplicationName",
                         "ApprovedApplicationList", "Hash")),
    15: ("Search", _p("Search", "", "Store", "Name", "Query", "Options", "Range", "Status", "Response", "Result", "Properties",
                      "Total", "EqualTo", "Value", "And", "Or", "FreeText", "", "DeepTraversal", "LongId", "RebuildResults",
                      "LessThan", "GreaterThan", "", "", "UserName", "Password", "ConversationId", "Picture", "MaxSize",
                      "MaxPictures")),
    16: ("GAL", _p("DisplayName", "Phone", "Office", "Title", "Company", "Alias", "FirstName", "LastName", "HomePhone",
                   "MobilePhone", "EmailAddress", "Picture", "Status", "Data")),
    17: ("AirSyncBase", _p("BodyPreference", "Type", "TruncationSize", "AllOrNone", "", "Body", "Data", "EstimatedDataSize",
                           "Truncated", "Attachments", "Attachment", "DisplayName", "FileReference", "Method", "ContentId",
                           "ContentLocation", "IsInline", "NativeBodyType", "ContentType", "Preview", "BodyPartPreference",
                           "BodyPart", "Status")),
    18: ("Settings", _p("Settings", "Status", "Get", "Set", "Oof", "OofState", "StartTime", "EndTime", "OofMessage",
                        "AppliesToInternal", "AppliesToExternalKnown", "AppliesToExternalUnknown", "Enabled", "ReplyMessage",
                        "BodyType", "DevicePassword", "Password", "DeviceInformation", "Model", "IMEI", "FriendlyName", "OS",
                        "OSLanguage", "PhoneNumber", "UserInformation", "EmailAddresses", "SmtpAddress", "UserAgent",
                        "EnableOutboundSMS", "MobileOperator", "PrimarySmtpAddress", "Accounts", "Account", "AccountId",
                        "AccountName", "UserDisplayName", "SendDisabled", "", "RightsManagementInformation")),
    19: ("DocumentLibrary", _p("LinkId", "DisplayName", "IsFolder", "CreationDate", "LastModifiedDate", "IsHidden",
                               "ContentLength", "ContentType")),
    20: ("ItemOperations", _p("ItemOperations", "Fetch", "Store", "Options", "Range", "Total", "Properties", "Data", "Status",
                              "Response", "Version", "Schema", "Part", "EmptyFolderContents", "DeleteSubFolders", "UserName",
                              "Password", "Move", "DstFldId", "ConversationId", "MoveAlways")),
    21: ("ComposeMail", _p("SendMail", "SmartForward", "SmartReply", "SaveInSentItems", "ReplaceMime", "", "Source", "FolderId",
                           "ItemId", "LongId", "InstanceId", "Mime", "ClientId", "Status", "AccountId")),
    22: ("Email2", _p("UmCallerID", "UmUserNotes", "UmAttDuration", "UmAttOrder", "ConversationId", "ConversationIndex",
                      "LastVerbExecuted", "LastVerbExecutionTime", "ReceivedAsBcc", "Sender", "CalendarType", "IsLeapMonth",
                      "AccountId", "FirstDayOfWeek", "MeetingMessageType")),
    23: ("Notes", _p("Subject", "MessageClass", "LastModifiedDate", "Categories", "Category")),
    24: ("RightsManagement", _p("RightsManagementSupport", "RightsManagementTemplates", "RightsManagementTemplate",
                                "RightsManagementLicense", "EditAllowed", "ReplyAllowed", "ReplyAllAllowed", "ForwardAllowed",
                                "ModifyRecipientsAllowed", "ExtractAllowed", "PrintAllowed", "ExportAllowed",
                                "ProgrammaticAccessAllowed", "Owner", "ContentExpiryDate", "TemplateID", "TemplateName",
                                "TemplateDescription", "ContentOwner", "RemoveRightsManagementDistribution")),
}
TOKENS: Dict[str, Tuple[int, int]] = {f"{pname}:{tag}": (page, tok) for page, (pname, tags) in PAGES.items() for tok, tag in tags.items()}


class WBXMLError(ValueError):
    pass


class Node:
    __slots__ = ("tag", "children", "text")

    def __init__(self, tag: str, children: Optional[List["Node"]] = None, text: Union[str, bytes, None] = None):
        self.tag, self.children, self.text = tag, list(children or []), text

    # ------------------------------------------------------------ building
    def add(self, tag: str, text: Union[str, bytes, int, None] = None, children: Optional[List["Node"]] = None) -> "Node":
        n = Node(tag if ":" in tag else f"{self.page}:{tag}", children, str(text) if isinstance(text, int) else text)
        self.children.append(n)
        return n

    @property
    def page(self) -> str:
        return self.tag.split(":", 1)[0]

    @property
    def name(self) -> str:
        return self.tag.split(":", 1)[1]

    # ------------------------------------------------------------ reading
    def find(self, name: str) -> Optional["Node"]:
        """First child whose name (without page) or full tag is <name>."""
        for c in self.children:
            if c.tag == name or c.name == name:
                return c
        return None

    def findall(self, name: str) -> List["Node"]:
        return [c for c in self.children if c.tag == name or c.name == name]

    def get(self, name: str, default: str = "") -> str:
        c = self.find(name)
        if c is None or c.text is None:
            return default
        return c.text if isinstance(c.text, str) else c.text.decode("utf-8", "replace")

    def path(self, *names: str) -> Optional["Node"]:
        n: Optional[Node] = self
        for x in names:
            n = n.find(x) if n is not None else None
        return n

    def walk(self) -> Iterator["Node"]:
        yield self
        for c in self.children:
            yield from c.walk()

    def __eq__(self, o) -> bool:
        return isinstance(o, Node) and (self.tag, self.text, self.children) == (o.tag, o.text, o.children)

    def __repr__(self) -> str:
        return f"Node({self.tag!r}, {len(self.children)} children, text={self.text!r:.40})"

    def xml(self, indent: int = 0) -> str:
        """Readable form for the log and tests."""
        pad = "  " * indent
        if self.children:
            inner = "\n".join(c.xml(indent + 1) for c in self.children)
            return f"{pad}<{self.tag}>\n{inner}\n{pad}</{self.tag}>"
        if self.text is None:
            return f"{pad}<{self.tag}/>"
        t = self.text if isinstance(self.text, str) else f"[{len(self.text)} bytes]"
        return f"{pad}<{self.tag}>{t[:200]}</{self.tag}>"


# ---------------------------------------------------------------- encode
def _mb(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def encode(root: Node) -> bytes:
    out = bytearray(HEADER)
    page = [0]

    def emit(n: Node) -> None:
        try:
            p, tok = TOKENS[n.tag]
        except KeyError:
            raise WBXMLError(f"unknown tag {n.tag}")
        if p != page[0]:
            out.extend((SWITCH_PAGE, p))
            page[0] = p
        has = bool(n.children) or n.text is not None
        out.append(tok | (0x40 if has else 0))
        if not has:
            return
        if n.text is not None:
            if isinstance(n.text, bytes):
                out.append(OPAQUE)
                out.extend(_mb(len(n.text)))
                out.extend(n.text)
            else:
                out.append(STR_I)
                out.extend(n.text.replace("\x00", "").encode("utf-8"))
                out.append(0)
        for c in n.children:
            emit(c)
        out.append(END)
    emit(root)
    return bytes(out)


# ---------------------------------------------------------------- decode
def decode(data: bytes, max_depth: int = 64) -> Node:
    if len(data) < 4:
        raise WBXMLError("too short")
    pos = 1                                   # version

    def mb() -> int:
        nonlocal pos
        v = 0
        for _ in range(5):
            if pos >= len(data):
                raise WBXMLError("truncated")
            b = data[pos]
            pos += 1
            v = (v << 7) | (b & 0x7F)
            if not b & 0x80:
                return v
        raise WBXMLError("bad integer")
    mb()                                      # public id
    mb()                                      # charset (UTF-8 assumed)
    strtbl = mb()
    pos += strtbl
    page = 0
    stack: List[Node] = []
    root: Optional[Node] = None
    while pos < len(data):
        b = data[pos]
        pos += 1
        if b == SWITCH_PAGE:
            if pos >= len(data):
                raise WBXMLError("truncated")
            page = data[pos]
            pos += 1
        elif b == END:
            if not stack:
                raise WBXMLError("unbalanced END")
            n = stack.pop()
            if not stack:
                root = n
                break
        elif b == STR_I:
            end = data.find(b"\x00", pos)
            if end < 0 or not stack:
                raise WBXMLError("bad string")
            s = data[pos:end].decode("utf-8", "replace")
            stack[-1].text = (stack[-1].text if isinstance(stack[-1].text, str) else "") + s
            pos = end + 1
        elif b == OPAQUE:
            ln = mb()
            if not stack or pos + ln > len(data):
                raise WBXMLError("bad opaque")
            stack[-1].text = bytes(data[pos:pos + ln])
            pos += ln
        elif b in (0x02, 0x04, 0x40, 0x41, 0x42, 0x43, 0x44, 0x80, 0x81, 0x82, 0x83, 0x84, 0xC0, 0xC1, 0xC2, 0xC4):
            raise WBXMLError(f"unsupported global token {b:#x}")
        else:
            tok = b & 0x3F
            pname, tags = PAGES.get(page, (f"Page{page}", {}))
            n = Node(f"{pname}:{tags.get(tok, f'Unknown{tok:02X}')}")
            if b & 0x80:
                raise WBXMLError("attributes are not used in ActiveSync")
            if stack:
                stack[-1].children.append(n)
            if b & 0x40:
                if len(stack) >= max_depth:
                    raise WBXMLError("too deep")
                stack.append(n)
            elif not stack:
                return n
    if root is None:
        raise WBXMLError("no document")
    return root
