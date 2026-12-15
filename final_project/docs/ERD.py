"""Generate the editable Draw.io ERD and a matching vector PDF."""

from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, ElementTree, indent

HERE = Path(__file__).resolve().parent
PDF = HERE.parents[1] / "output" / "pdf"

# Coordinates shared by the editable source and the PDF export.
PAGES = [
    ("Operational data store", {
        "UserAccount": (35,100,"PK UserID|DisplayName, Email"), "UserRole": (35,260,"PK/FK UserID, RoleCode"),
        "BusinessRole": (35,420,"PK RoleCode"), "SessionIdentity": (250,100,"PK LoginName|SystemID, FK PersonID"),
        "DirectorLibrary": (250,260,"PK/FK UserID, LibraryID"), "Library": (475,100,"PK LibraryID|Name, City, Status"),
        "Donation": (475,260,"PK DonationID|FK DonorUserID, LibraryID|DonationStatus, DecisionNote"),
        "DonationReceipt": (765,260,"PK/FK DonationID|IssuedAt"),
        "DonationItem": (475,435,"PK DonationItemID|UQ/FK DonationID, FK BookTitleID|OfferedQuantity, AcceptedQuantity"),
        "BookTitle": (35,595,"PK BookTitleID|FK CategoryID"), "BookCategory": (35,775,"PK CategoryID"),
        "BookCopy": (475,610,"PK BookCopyID|FK BookTitleID, DonationItemID|FK CurrentLibraryID, CopyStatus"),
        "Loan": (735,610,"PK LoanID|FK BookCopyID, PatronUserID|UQ generated ActiveBookCopyID"),
        "Visit": (735,100,"PK VisitID|FK PatronUserID, LibraryID"),
        "InventoryAdjustment": (735,775,"PK AdjustmentID|FK BookCopyID, DirectorUserID"),
    }, [
        ("UserAccount","SessionIdentity","1 : 0..N"),("UserAccount","UserRole","1 : 0..N"),("BusinessRole","UserRole","1 : 0..N"),
        ("UserAccount","DirectorLibrary","1 : 0..N"),("Library","DirectorLibrary","1 : 0..N"),("Library","Visit","1 : 0..N"),
        ("Library","Donation","1 : 0..N"),("Donation","DonationReceipt","1 : 0..1"),("Donation","DonationItem","1 : 1"),
        ("BookCategory","BookTitle","1 : 0..N"),("BookTitle","BookCopy","1 : 0..N"),("DonationItem","BookCopy","1 : 0..N"),
        ("BookCopy","Loan","1 : 0..N"),("BookCopy","InventoryAdjustment","1 : 0..N"),
    ], "DonationReceipt shares Donation's PK/FK. Submitted: zero receipts. Decided: exactly one."),
    ("Operational foreign keys by role", {
        "UserAccount": (45,150,"PK UserID"),
        "Library": (735,150,"PK LibraryID"),
        "Donation": (390,125,"PK DonationID|Donor required; decision actor optional|Receiving library required"),
        "Loan": (390,290,"PK LoanID|Patron and checkout required|Return actor and library optional"),
        "BookCopy": (390,455,"PK BookCopyID|Registered-by user required|Current library and donation source optional"),
        "DonationItem": (735,470,"PK DonationItemID"),
        "Visit": (390,620,"PK VisitID|Patron, recorder and library required"),
        "InventoryAdjustment": (390,785,"PK AdjustmentID|Director and copy required|Previous/new library optional"),
    }, [
        ("UserAccount","Donation","donor / decision actor"),("Library","Donation","receiving library"),
        ("UserAccount","Loan","patron / checkout actor / return actor"),("Library","Loan","checkout / return"),
        ("UserAccount","BookCopy","registered by"),("Library","BookCopy","current location"),
        ("DonationItem","BookCopy","optional donation source"),("BookCopy","Loan","loaned copy"),
        ("UserAccount","Visit","patron / recorder"),("Library","Visit","visited library"),
        ("UserAccount","InventoryAdjustment","director"),("Library","InventoryAdjustment","previous / new"),
    ], "Physical foreign-key roles. Required and optional refer to the child row."),
    ("Operational workflow and audit", {
        "DonationTransition": (35,110,"PK FromState, ActionCode|FK RoleCode, ToState, QuantityRule"),
        "TransitionField": (345,110,"PK FromState, ActionCode, FieldCode|FK IndicatorCode, FieldType"),
        "Indicator": (650,110,"PK IndicatorCode|Pattern, bounds"),
        "IndicatorValue": (650,260,"PK/FK IndicatorCode, ValueCode|Label, DisplayOrder"),
        "DonationHistory": (35,390,"PK VersionID|Donation snapshot"),
        "DonationItemHistory": (345,390,"PK VersionID|DonationItem snapshot"),
        "DonationReceiptHistory": (650,390,"PK VersionID|DonationReceipt snapshot"),
        "RejectedOperation": (35,565,"PK AttemptID|DonationID, actor, reason"),
        "final_donation_audit": (345,565,"VIEW: state, quantity, receipt, attempts|Who, when, before and after"),
        "BookCopyHistory": (345,735,"PK VersionID|BookCopy snapshot"),
        "LoanHistory": (650,735,"PK VersionID|Loan snapshot"),
    }, [
        ("DonationTransition","TransitionField","1 : 0..N"),("Indicator","TransitionField","1 : 0..N"),
        ("Indicator","IndicatorValue","1 : 0..N"),("DonationHistory","final_donation_audit","state"),
        ("DonationItemHistory","final_donation_audit","quantity"),("DonationReceiptHistory","final_donation_audit","receipt"),
        ("RejectedOperation","final_donation_audit","failed attempt"),
    ], "Each history mirrors the core table's columns and adds actor, operation and validity metadata."),
    ("Temporal coverage and deployment", {
        "LibraryHistory": (35,110,"PK VersionID|Library lifecycle"),
        "VisitHistory": (345,110,"PK VersionID|Immutable visit snapshot"),
        "InventoryAdjustmentHistory": (650,110,"PK VersionID|Immutable reconciliation snapshot"),
        "BookTitleHistory": (35,255,"PK VersionID|Catalog snapshot"),
        "UserAccountHistory": (345,255,"PK VersionID|Restricted identity snapshot"),
        "UserRoleHistory": (650,255,"PK VersionID|Role assignment / revocation"),
        "DirectorLibraryHistory": (35,400,"PK VersionID|Library assignment / revocation"),
        "SessionIdentityHistory": (345,400,"PK VersionID|Provisioned identity mapping"),
        "SourceIdentity": (650,400,"PK SingletonID|Immutable source UUID by deployment"),
        "BuildRelease": (35,565,"PK Version|GitSHA, ManifestSHA, Status"),
        "MigrationJournal": (345,565,"PK StepName|StepSHA, Status, AppliedAt"),
        "ObjectVersion": (650,565,"PK ReleaseVersion, ObjectKey|DefinitionSHA"),
        "DonationRequest": (35,725,"PK PersonID, RequestKey|PayloadSHA, FK DonationID"),
    }, [
        ("BuildRelease","MigrationJournal","execution lineage"),("MigrationJournal","ObjectVersion","verification evidence"),
    ], "Operational histories preserve row versions. Deployment objects record migration and definition checksums."),
    ("Warehouse and reporting", {
        "ODS WarehouseChange": (35,160,"PK ChangeID|EventAt, LibraryID, EventType|EntityID, Quantity"),
        "ODS Library": (35,390,"PK LibraryID|LibraryName, City"),
        "Warehouse fact_activity": (345,160,"PK change_id|event_at, library_id, event_type|entity_id, quantity"),
        "Warehouse dim_library": (345,390,"PK library_id|library_name, region"),
        "Warehouse load_checkpoint": (345,620,"PK singleton|last_id, source_id"),
        "Warehouse warehouse_version": (35,620,"PK version|definition_sha"),
        "Reporting reporting_version": (685,620,"PK version|definition_sha"),
        "Reporting quarterly_library_activity": (685,265,"quarter_start, library_id, region|Checkouts, returns, visits|Offered, decided, accepted copies"),
    }, [
        ("ODS WarehouseChange","Warehouse fact_activity","incremental sweep"),
        ("ODS Library","Warehouse dim_library","dimension refresh"),
        ("Warehouse dim_library","Warehouse fact_activity","1 : 0..N"),
        ("Warehouse fact_activity","Reporting quarterly_library_activity","quarterly aggregates"),
        ("Warehouse fact_activity","Warehouse load_checkpoint","commit with facts"),
    ], "ODS in MySQL 8. Warehouse and reporting are separate DuckDB database files."),
]
WIDTH, HEIGHT, CARD_W, CARD_H = 1000, 930, 220, 90


def drawio():
    root = Element("mxfile", host="app.diagrams.net")
    for label, entities, links, note in PAGES:
        diagram = SubElement(root,"diagram",name=label)
        model = SubElement(diagram,"mxGraphModel",page="1",pageWidth=str(WIDTH),pageHeight=str(HEIGHT))
        cells = SubElement(model,"root")
        SubElement(cells,"mxCell",id="0")
        SubElement(cells,"mxCell",id="1",parent="0")
        for cid, value, x, y, width, height, style in [
            ("heading",label,35,20,920,34,"text;fontSize=24;fontStyle=1;align=left;"),
            ("note",note,35,52,920,30,"text;fontSize=13;align=left;"),
            *[(name, f"<b>{name}</b><br>"+details.replace("|","<br>"), x,y,CARD_W,CARD_H,
               "rounded=1;whiteSpace=wrap;html=1;fillColor=#edf5ef;strokeColor=#41665b;align=left;spacing=9;")
              for name,(x,y,details) in entities.items()],
        ]:
            cell=SubElement(cells,"mxCell",id=cid,value=value,style=style,parent="1",vertex="1")
            SubElement(cell,"mxGeometry",x=str(x),y=str(y),width=str(width),height=str(height),attrib={"as":"geometry"})
        for count,(source,target,caption) in enumerate(links):
            a,b="none","block"
            if caption.startswith("1 :"):
                a="ERmandOne"
                b="ERzeroToMany" if caption.endswith("N") else "ERzeroToOne" if "0..1" in caption else "ERmandOne"
            edge_label = caption
            if target == "DonationReceipt":
                edge_label = "1 : 0..1 (identifying)"
            cell=SubElement(cells,"mxCell",id=f"edge-{count}",value=caption,source=source,target=target,edge="1",parent="1",
                            style=f"edgeStyle=orthogonalEdgeStyle;rounded=0;startArrow={a};endArrow={b};labelBackgroundColor=#ffffff;strokeColor=#41665b;")
            cell.set("value",edge_label)
            SubElement(cell,"mxGeometry",relative="1",attrib={"as":"geometry"})
    indent(root)
    ElementTree(root).write(HERE / "KOHA-Lite_Final_ERD.drawio",encoding="utf-8",xml_declaration=True)


def pdf():
    from reportlab.pdfgen.canvas import Canvas

    c = Canvas(str(PDF / "KOHA-Lite_Final_ERD.pdf"), pagesize=(WIDTH, HEIGHT))
    c.setTitle("KOHA-Lite Final ERD")
    for label, entities, links, note in PAGES:
        c.setFillColor("#163638")
        c.setFont("Helvetica-Bold",24)
        c.drawString(35,HEIGHT-45,label)
        c.setFont("Helvetica",12)
        c.drawString(35,HEIGHT-66,note)
        for source,target,caption in links:
            sx,sy,_=entities[source]
            tx,ty,_=entities[target]
            if abs(tx-sx) >= CARD_W:
                ax=sx+CARD_W if sx<tx else sx
                bx=tx if sx<tx else tx+CARD_W
                ay,by=sy+CARD_H/2,ty+CARD_H/2
                mx=(ax+bx)/2
                points=[(ax,ay),(mx,ay),(mx,by),(bx,by)]
                lx,ly=mx,((ay+by)/2 if ay!=by else ay)-4
            else:
                ax,bx=sx+CARD_W/2,tx+CARD_W/2
                ay=sy+CARD_H if sy<ty else sy
                by=ty if sy<ty else ty+CARD_H
                my=(ay+by)/2
                points=[(ax,ay),(ax,my),(bx,my),(bx,by)]
                lx,ly=(ax+bx)/2,my-4
            c.setStrokeColor("#52796e")
            for (x1,y1),(x2,y2) in zip(points, points[1:]):
                c.line(x1,HEIGHT-y1,x2,HEIGHT-y2)
            c.setFont("Helvetica",9)
            span=c.stringWidth(caption,"Helvetica",9)
            c.setFillColor("#ffffff")
            c.rect(lx-span/2-2,HEIGHT-ly-2,span+4,10,fill=1,stroke=0)
            c.setFillColor("#173e35")
            c.drawCentredString(lx,HEIGHT-ly,caption)
        for name,(x,y,details) in entities.items():
            c.setFillColor("#edf5ef")
            c.setStrokeColor("#41665b")
            c.roundRect(x,HEIGHT-y-CARD_H,CARD_W,CARD_H,7,fill=1,stroke=1)
            c.setFillColor("#163638")
            title_size=11 if len(name)<31 else 10
            c.setFont("Helvetica-Bold",title_size)
            c.drawString(x+9,HEIGHT-y-19,name)
            c.setFont("Helvetica",10)
            for index,line in enumerate(details.split("|")):
                c.drawString(x+9,HEIGHT-y-38-12*index,line)
        c.showPage()
    c.save()


if __name__ == "__main__":
    drawio()
    pdf()
