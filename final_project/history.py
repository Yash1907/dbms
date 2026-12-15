"""Generate same-column temporal history from the installed ODS schema."""

DEFINER = "DEFINER='koha_final_definer'@'localhost'"
CORE = {
    "Donation": ("DonationID",), "DonationItem": ("DonationItemID",),
    "DonationReceipt": ("DonationID",), "BookCopy": ("BookCopyID",), "Loan": ("LoanID",),
    "Library": ("LibraryID",), "Visit": ("VisitID",), "InventoryAdjustment": ("AdjustmentID",),
    "BookTitle": ("BookTitleID",), "UserAccount": ("UserID",),
    "UserRole": ("UserID", "RoleCode"), "DirectorLibrary": ("UserID", "LibraryID"),
    "SessionIdentity": ("LoginName",),
}
IMMUTABLE = {"DonationReceipt", "Visit", "InventoryAdjustment"}
REMOVABLE = {"UserRole", "DirectorLibrary", "SessionIdentity"}


def outbox(table, operation):
    events = {
        ("Donation", "INSERT"): ("NEW.SubmittedAt", "NEW.ReceivingLibraryID", "DONATION_OFFERED", "NEW.DonationID", "1"),
        ("Donation", "UPDATE"): ("NEW.DecidedAt", "NEW.ReceivingLibraryID", "DONATION_DECIDED", "NEW.DonationID",
                                  "(SELECT COALESCE(AcceptedQuantity,0) FROM DonationItem WHERE DonationID=NEW.DonationID)"),
        ("Loan", "INSERT"): ("NEW.CheckoutAt", "NEW.CheckoutLibraryID", "CHECKOUT", "NEW.LoanID", "1"),
        ("Loan", "UPDATE"): ("NEW.ReturnedAt", "NEW.ReturnLibraryID", "RETURN", "NEW.LoanID", "1"),
        ("Visit", "INSERT"): ("NEW.VisitedAt", "NEW.LibraryID", "VISIT", "NEW.VisitID", "1"),
    }
    if (table, operation) not in events:
        return ""
    timestamp, library, event, entity, quantity = events[table, operation]
    condition = {("Donation", "UPDATE"): "NEW.DonationStatus<>OLD.DonationStatus AND NEW.DecidedAt IS NOT NULL",
                 ("Loan", "UPDATE"): "OLD.ReturnedAt IS NULL AND NEW.ReturnedAt IS NOT NULL"}.get((table, operation), "TRUE")
    # The singleton is locked until commit. IDs become visible in commit order,
    # so the loader cannot skip a lower ID from an unfinished transaction.
    sql = f"""IF {condition} THEN
        UPDATE ChangeSequence SET LastID=LastID+1 WHERE SingletonID=1;
        INSERT INTO WarehouseChange (ChangeID,EventAt,LibraryID,EventType,EntityID,Quantity)
        SELECT LastID,{timestamp},{library},'{event}',{entity},{quantity} FROM ChangeSequence WHERE SingletonID=1;
    END IF;"""
    if (table, operation) == ("Loan", "INSERT"):
        sql += """IF NEW.ReturnedAt IS NOT NULL THEN
            UPDATE ChangeSequence SET LastID=LastID+1 WHERE SingletonID=1;
            INSERT INTO WarehouseChange (ChangeID,EventAt,LibraryID,EventType,EntityID,Quantity)
            SELECT LastID,NEW.ReturnedAt,NEW.ReturnLibraryID,'RETURN',NEW.LoanID,1 FROM ChangeSequence WHERE SingletonID=1;
        END IF;"""
    return sql


def install_history(cursor):
    # Stop writers while replacing triggers. The migration is replayable if MySQL DDL stops mid-run.
    cursor.execute("DROP TRIGGER IF EXISTS final_Visit_INSERT")
    for table, keys in CORE.items():
        key_list = ",".join(f"`{key}`" for key in keys)
        # Stored generated values are snapshotted as ordinary typed columns.
        cursor.execute("SELECT COLUMN_NAME,COLUMN_TYPE,CHARACTER_SET_NAME,COLLATION_NAME,IS_NULLABLE "
                       "FROM information_schema.columns WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
                       "ORDER BY ORDINAL_POSITION", (table,))
        columns = cursor.fetchall()
        snapshot = []
        for name, datatype, charset, collation, nullable in columns:
            character = f" CHARACTER SET {charset} COLLATE {collation}" if charset else ""
            snapshot.append(f"`{name}` {datatype}{character}" + (" NOT NULL" if nullable == "NO" else ""))
        cursor.execute(f"""CREATE TABLE IF NOT EXISTS {table}History (
            VersionID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            ValidFrom DATETIME(6) NOT NULL, ActorPersonID BIGINT UNSIGNED NULL,
            ActorSystemID VARCHAR(32) NOT NULL, DatabaseLogin VARCHAR(288) NOT NULL,
            Operation ENUM('CREATE','UPDATE','DELETE','BASELINE') NOT NULL, {','.join(snapshot)},
            INDEX ix_entity_version ({key_list},VersionID)
        ) ENGINE=InnoDB""")
        cursor.execute("SELECT COLUMN_TYPE FROM information_schema.columns WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='Operation'", (f"{table}History",))
        if "BASELINE" not in cursor.fetchone()[0]:
            cursor.execute(f"ALTER TABLE {table}History MODIFY Operation ENUM('CREATE','UPDATE','DELETE','BASELINE') NOT NULL")
        names = ",".join(f"`{row[0]}`" for row in columns)
        same_keys = " AND ".join(f"h.`{key}`=s.`{key}`" for key in keys)
        base_values = ",".join(f"s.`{row[0]}`" for row in columns)
        cursor.execute(f"""INSERT INTO {table}History (ValidFrom,ActorSystemID,DatabaseLogin,Operation,{names})
            SELECT UTC_TIMESTAMP(6),'deployment',USER(),'BASELINE',{base_values} FROM {table} s
            WHERE NOT EXISTS (SELECT 1 FROM {table}History h WHERE {same_keys})""")
        operations = ["INSERT"] if table in IMMUTABLE else ["INSERT", "UPDATE"]
        if table in REMOVABLE:
            operations.append("DELETE")
        for operation in operations:
            action = "CREATE" if operation == "INSERT" else operation
            record = "OLD" if operation == "DELETE" else "NEW"
            values = ",".join(f"CASE WHEN {record}.LoanStatus='ACTIVE' THEN {record}.BookCopyID ELSE NULL END"
                              if row[0] == "ActiveBookCopyID" else f"{record}.`{row[0]}`" for row in columns)
            cursor.execute(f"DROP TRIGGER IF EXISTS final_{table}_{operation}")
            cursor.execute(f"""CREATE {DEFINER} TRIGGER final_{table}_{operation}
            AFTER {operation} ON {table} FOR EACH ROW BEGIN
                INSERT INTO {table}History (ValidFrom,ActorPersonID,ActorSystemID,DatabaseLogin,Operation,{names})
                VALUES (UTC_TIMESTAMP(6),final_person(),
                    COALESCE((SELECT SystemID FROM SessionIdentity WHERE LoginName=SUBSTRING_INDEX(USER(),'@',1)),'maintenance'),
                    USER(),'{action}',{values});
                {outbox(table, operation)}
            END""")
        cursor.execute(f"""CREATE OR REPLACE {DEFINER} VIEW {table}Versions AS
            SELECT h.*, LEAD(ValidFrom) OVER (PARTITION BY {key_list} ORDER BY VersionID) AS ValidTo
            FROM {table}History h""")
    for table in [*(f"{name}History" for name in CORE), "RejectedOperation", "WarehouseChange", *IMMUTABLE]:
        for operation in ("UPDATE", "DELETE"):
            cursor.execute(f"DROP TRIGGER IF EXISTS final_{table}_block_{operation}")
            cursor.execute(f"""CREATE {DEFINER} TRIGGER final_{table}_block_{operation}
                BEFORE {operation} ON {table} FOR EACH ROW
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001, MESSAGE_TEXT='History and receipts are append-only.'""")
    for table in CORE.keys() - IMMUTABLE - REMOVABLE:
        cursor.execute(f"DROP TRIGGER IF EXISTS final_{table}_block_DELETE")
        cursor.execute(f"""CREATE {DEFINER} TRIGGER final_{table}_block_DELETE BEFORE DELETE ON {table} FOR EACH ROW
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001, MESSAGE_TEXT='Core operational records cannot be deleted.'""")
