CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_session AS
SELECT si.SystemID,si.PersonID,u.DisplayName,ur.RoleCode
FROM SessionIdentity si JOIN UserAccount u ON u.UserID=si.PersonID AND u.IsActive
JOIN UserRole ur ON ur.UserID=u.UserID WHERE si.LoginName=SUBSTRING_INDEX(USER(),'@',1);

CREATE DEFINER='koha_final_definer'@'localhost' VIEW final_donation_scope AS
SELECT d.DonationID,d.DonorUserID,d.ReceivingLibraryID,d.DonationStatus,d.SubmittedAt,d.DecidedAt,d.DecisionNote,
       i.BookTitleID,t.Title,i.OfferedQuantity,i.AcceptedQuantity,r.IssuedAt
FROM Donation d JOIN DonationItem i USING (DonationID) JOIN BookTitle t ON t.BookTitleID=i.BookTitleID
LEFT JOIN DonationReceipt r USING (DonationID)
WHERE d.DonorUserID=final_person() OR EXISTS (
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
SELECT h.DonationID,h.ValidFrom AS EventAt,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,
    'Donation' AS Entity,h.VersionID AS EventID,h.DonationStatus AS Event,
    JSON_OBJECT('state',LAG(h.DonationStatus) OVER (PARTITION BY h.DonationID ORDER BY h.VersionID)) AS BeforeData,
    JSON_OBJECT('state',h.DonationStatus,'reason',h.DecisionNote) AS AfterData
FROM DonationVersions h JOIN final_donation_scope s USING (DonationID)
UNION ALL
SELECT h.DonationID,h.ValidFrom,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,'Donation item',h.VersionID,
    IF(h.AcceptedQuantity IS NULL,'OFFER_RECORDED','QUANTITY_DECIDED'),
    JSON_OBJECT('accepted',LAG(h.AcceptedQuantity) OVER (PARTITION BY h.DonationItemID ORDER BY h.VersionID)),
    JSON_OBJECT('offered',h.OfferedQuantity,'accepted',h.AcceptedQuantity)
FROM DonationItemVersions h JOIN final_donation_scope s USING (DonationID)
UNION ALL
SELECT h.DonationID,h.ValidFrom,h.ValidTo,h.ActorSystemID,h.ActorPersonID,h.DatabaseLogin,'Receipt',h.VersionID,
    'RECEIPT_ISSUED',NULL,JSON_OBJECT('issuedAt',h.IssuedAt)
FROM DonationReceiptVersions h JOIN final_donation_scope s USING (DonationID)
UNION ALL
SELECT h.DonationID,h.RecordedAt,NULL,h.SystemID,h.PersonID,h.DatabaseLogin,'Rejected attempt',h.AttemptID,
    h.ActionCode,h.BeforeData,JSON_OBJECT('reason',h.Reason,'error',h.ErrorNumber)
FROM RejectedOperation h JOIN final_donation_scope s USING (DonationID)
WHERE EXISTS (SELECT 1 FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
              WHERE dl.UserID=final_person() AND dl.LibraryID=s.ReceivingLibraryID);

DELIMITER //
CREATE DEFINER='koha_final_definer'@'localhost' PROCEDURE final_checkout(IN p_copy BIGINT UNSIGNED,IN p_library BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE v_actor BIGINT UNSIGNED DEFAULT final_person();
    IF v_actor IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001,MESSAGE_TEXT='A mapped patron login is required.';
    END IF;
    CALL sp_CheckoutCopy(v_actor,v_actor,p_copy,p_library,NULL,@final_loan_id);
    SELECT @final_loan_id AS LoanID;
END//

CREATE DEFINER='koha_final_definer'@'localhost' PROCEDURE final_return(IN p_loan BIGINT UNSIGNED,IN p_library BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE v_actor BIGINT UNSIGNED DEFAULT final_person();
    IF v_actor IS NULL OR NOT EXISTS (SELECT 1 FROM Loan WHERE LoanID=p_loan AND PatronUserID=v_actor) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001,MESSAGE_TEXT='This loan is unavailable to the current patron.';
    END IF;
    CALL sp_ReturnCopy(v_actor,p_loan,p_library,NULL);
END//
DELIMITER ;
