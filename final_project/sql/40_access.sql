CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_session AS
SELECT si.SystemID,si.PersonID,u.DisplayName,ur.RoleCode
FROM SessionIdentity si JOIN UserAccount u ON u.UserID=si.PersonID AND u.IsActive
JOIN UserRole ur ON ur.UserID=u.UserID WHERE si.LoginName=SUBSTRING_INDEX(USER(),'@',1);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_donation_scope AS
SELECT d.DonationID,d.DonorUserID,d.ReceivingLibraryID,d.DonationStatus,d.SubmittedAt,d.DecidedAt,d.DecisionNote,
       i.BookTitleID,t.Title,i.OfferedQuantity,i.AcceptedQuantity,r.IssuedAt
FROM Donation d JOIN DonationItem i USING (DonationID) JOIN BookTitle t ON t.BookTitleID=i.BookTitleID
LEFT JOIN DonationReceipt r USING (DonationID)
WHERE d.DonorUserID=final_person() OR EXISTS (SELECT 1 FROM final_session WHERE RoleCode='AUDITOR') OR EXISTS (
    SELECT 1 FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
    WHERE dl.UserID=final_person() AND dl.LibraryID=d.ReceivingLibraryID
);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_loan_scope AS
SELECT l.LoanID,l.BookCopyID,
    CASE WHEN l.PatronUserID=final_person() OR checkout_director.UserID IS NOT NULL THEN l.CheckoutAt END AS CheckoutAt,
    CASE WHEN l.PatronUserID=final_person() OR return_director.UserID IS NOT NULL THEN l.ReturnedAt END AS ReturnedAt,
    CASE WHEN l.PatronUserID=final_person() OR checkout_director.UserID IS NOT NULL THEN l.CheckoutLibraryID END AS CheckoutLibraryID,
    CASE WHEN l.PatronUserID=final_person() OR return_director.UserID IS NOT NULL THEN l.ReturnLibraryID END AS ReturnLibraryID,
    l.LoanStatus,t.Title
FROM Loan l JOIN BookCopy c USING (BookCopyID) JOIN BookTitle t USING (BookTitleID)
LEFT JOIN UserRole director ON director.UserID=final_person() AND director.RoleCode='DIRECTOR'
LEFT JOIN DirectorLibrary checkout_director ON checkout_director.UserID=director.UserID AND checkout_director.LibraryID=l.CheckoutLibraryID
LEFT JOIN DirectorLibrary return_director ON return_director.UserID=director.UserID AND return_director.LibraryID=l.ReturnLibraryID
WHERE l.PatronUserID=final_person() OR checkout_director.UserID IS NOT NULL OR return_director.UserID IS NOT NULL;

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_managed_library AS
SELECT dl.LibraryID FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
WHERE dl.UserID=final_person();

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_checkouts AS
SELECT l.LoanID,t.Title,l.CheckoutLibraryID,l.CheckoutAt,l.LoanStatus
FROM SessionIdentity si JOIN UserAccount u ON u.UserID=si.PersonID AND u.IsActive
JOIN Loan l JOIN BookCopy c USING (BookCopyID) JOIN BookTitle t USING (BookTitleID)
LEFT JOIN UserRole ur ON ur.UserID=si.PersonID AND ur.RoleCode='DIRECTOR'
LEFT JOIN DirectorLibrary dl ON dl.UserID=ur.UserID AND dl.LibraryID=l.CheckoutLibraryID
WHERE si.LoginName=SUBSTRING_INDEX(USER(),'@',1) AND (l.PatronUserID=si.PersonID OR dl.UserID IS NOT NULL);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_returns AS
SELECT l.LoanID,t.Title,l.ReturnLibraryID,l.ReturnedAt
FROM SessionIdentity si JOIN UserAccount u ON u.UserID=si.PersonID AND u.IsActive
JOIN Loan l JOIN BookCopy c USING (BookCopyID) JOIN BookTitle t USING (BookTitleID)
LEFT JOIN UserRole ur ON ur.UserID=si.PersonID AND ur.RoleCode='DIRECTOR'
LEFT JOIN DirectorLibrary dl ON dl.UserID=ur.UserID AND dl.LibraryID=l.ReturnLibraryID
WHERE si.LoginName=SUBSTRING_INDEX(USER(),'@',1) AND l.ReturnedAt IS NOT NULL
  AND (l.PatronUserID=si.PersonID OR dl.UserID IS NOT NULL);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_visit_scope AS
SELECT v.VisitID,v.LibraryID,v.VisitedAt,v.RecordingMethod
FROM Visit v WHERE v.PatronUserID=final_person() OR EXISTS (
    SELECT 1 FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
    WHERE dl.UserID=final_person() AND dl.LibraryID=v.LibraryID
);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_donation_audit AS
WITH donation_diffs AS (
    SELECT h.*,LAG(h.DonationStatus) OVER w AS PriorState,LAG(h.DecisionNote) OVER w AS PriorReason
    FROM DonationVersions h WINDOW w AS (PARTITION BY h.DonationID ORDER BY h.VersionID)
), item_diffs AS (
    SELECT h.*,LAG(h.AcceptedQuantity) OVER w AS PriorAccepted,LAG(h.OfferedQuantity) OVER w AS PriorOffered,
        LAG(h.BookTitleID) OVER w AS PriorTitle
    FROM DonationItemVersions h WINDOW w AS (PARTITION BY h.DonationItemID ORDER BY h.VersionID)
)
SELECT h.DonationID,h.ValidFrom AS EventAt,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,
    'Donation' AS Entity,h.VersionID AS EventID,h.DonationStatus AS Event,
    JSON_OBJECT('state',h.PriorState,'reason',h.PriorReason) AS BeforeData,
    JSON_OBJECT('state',h.DonationStatus,'reason',h.DecisionNote) AS AfterData
FROM donation_diffs h JOIN final_donation_scope s USING (DonationID)
WHERE h.Operation IN ('CREATE','BASELINE') OR NOT (h.PriorState<=>h.DonationStatus AND h.PriorReason<=>h.DecisionNote)
UNION ALL
SELECT h.DonationID,h.ValidFrom,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,'Donation item',h.VersionID,
    IF(h.AcceptedQuantity IS NULL,'OFFER_RECORDED','QUANTITY_DECIDED'),
    JSON_OBJECT('offered',h.PriorOffered,'accepted',h.PriorAccepted,'titleId',h.PriorTitle),
    JSON_OBJECT('offered',h.OfferedQuantity,'accepted',h.AcceptedQuantity,'titleId',h.BookTitleID)
FROM item_diffs h JOIN final_donation_scope s USING (DonationID)
WHERE h.Operation IN ('CREATE','BASELINE') OR NOT (
    h.PriorAccepted<=>h.AcceptedQuantity AND h.PriorOffered<=>h.OfferedQuantity AND h.PriorTitle<=>h.BookTitleID)
UNION ALL
SELECT h.DonationID,h.ValidFrom,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,'Receipt',h.VersionID,
    'RECEIPT_ISSUED',NULL,JSON_OBJECT('issuedAt',h.IssuedAt)
FROM DonationReceiptVersions h JOIN final_donation_scope s USING (DonationID)
UNION ALL
SELECT h.DonationID,h.RecordedAt,NULL,h.SystemID,h.PersonID,h.DatabaseLogin,'Rejected attempt',h.AttemptID,
    h.ActionCode,h.BeforeData,JSON_OBJECT('reason',h.Reason,'error',h.ErrorNumber)
FROM RejectedOperation h JOIN final_donation_scope s USING (DonationID)
WHERE EXISTS (SELECT 1 FROM final_session WHERE RoleCode='AUDITOR') OR EXISTS (SELECT 1 FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
              WHERE dl.UserID=final_person() AND dl.LibraryID=s.ReceivingLibraryID);

DELIMITER //
CREATE DEFINER='koha_final_definer'@'localhost' PROCEDURE final_checkout(IN p_copy BIGINT UNSIGNED,IN p_library BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE v_actor BIGINT UNSIGNED DEFAULT final_person();
    DECLARE v_reason VARCHAR(128);
    DECLARE EXIT HANDLER FOR 1644
    BEGIN
        GET DIAGNOSTICS CONDITION 1 v_reason=MESSAGE_TEXT;
        IF v_reason IN ('Copy is not available.','Book copy does not exist.') THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31003,MESSAGE_TEXT='This copy is no longer available. Refresh the catalog.';
        ELSEIF v_reason='Copy is not at the selected active library.' THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002,MESSAGE_TEXT='Select an available copy at its current library.';
        ELSE
            RESIGNAL;
        END IF;
    END;
    IF v_actor IS NULL OR NOT fn_HasRole(v_actor,'PATRON') THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001,MESSAGE_TEXT='A mapped patron login is required.';
    END IF;
    CALL sp_CheckoutCopy(v_actor,v_actor,p_copy,p_library,NULL,@final_loan_id);
    SELECT @final_loan_id AS LoanID;
END//

CREATE DEFINER='koha_final_definer'@'localhost' PROCEDURE final_return(IN p_loan BIGINT UNSIGNED,IN p_library BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE v_actor BIGINT UNSIGNED DEFAULT final_person();
    DECLARE v_reason VARCHAR(128);
    DECLARE EXIT HANDLER FOR 1644
    BEGIN
        GET DIAGNOSTICS CONDITION 1 v_reason=MESSAGE_TEXT;
        IF v_reason='Loan is not active; duplicate return rejected.' THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31003,MESSAGE_TEXT='This loan has already been returned.';
        ELSEIF v_reason='Return library is not active.' THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002,MESSAGE_TEXT='Choose an active return library.';
        ELSE
            RESIGNAL;
        END IF;
    END;
    IF v_actor IS NULL OR NOT fn_HasRole(v_actor,'PATRON')
       OR NOT EXISTS (SELECT 1 FROM Loan WHERE LoanID=p_loan AND PatronUserID=v_actor) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001,MESSAGE_TEXT='This loan is unavailable to the current patron.';
    END IF;
    CALL sp_ReturnCopy(v_actor,p_loan,p_library,NULL);
END//
DELIMITER ;
