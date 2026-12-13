DELIMITER //

CREATE DEFINER='koha_final_definer'@'localhost' FUNCTION final_person() RETURNS BIGINT UNSIGNED
READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT si.PersonID FROM SessionIdentity si JOIN UserAccount u ON u.UserID=si.PersonID
        WHERE si.LoginName=SUBSTRING_INDEX(USER(),'@',1) AND u.IsActive=TRUE)//

CREATE DEFINER='koha_final_definer'@'localhost' PROCEDURE final_donation(
    IN p_id BIGINT UNSIGNED, IN p_action VARCHAR(80), IN p_payload JSON
)
SQL SECURITY DEFINER
BEGIN
    DECLARE v_id BIGINT UNSIGNED DEFAULT p_id;
    DECLARE v_item BIGINT UNSIGNED;
    DECLARE v_actor BIGINT UNSIGNED;
    DECLARE v_system VARCHAR(32);
    DECLARE v_library BIGINT UNSIGNED;
    DECLARE v_title BIGINT UNSIGNED;
    DECLARE v_donor BIGINT UNSIGNED;
    DECLARE v_offered INT;
    DECLARE v_quantity INT;
    DECLARE v_state VARCHAR(24) DEFAULT 'NEW';
    DECLARE v_next VARCHAR(24);
    DECLARE v_role VARCHAR(20);
    DECLARE v_rule VARCHAR(8);
    DECLARE v_reason VARCHAR(40);
    DECLARE v_note VARCHAR(567);
    DECLARE v_before JSON;
    DECLARE v_count INT;
    DECLARE v_request_key CHAR(36);
    DECLARE v_request_sha CHAR(64);
    DECLARE v_previous_sha CHAR(64);
    DECLARE v_previous_id BIGINT UNSIGNED;
    DECLARE v_error INT;
    DECLARE v_message VARCHAR(512);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        GET DIAGNOSTICS CONDITION 1 v_error=MYSQL_ERRNO, v_message=MESSAGE_TEXT;
        ROLLBACK;
        BEGIN
            DECLARE EXIT HANDLER FOR SQLEXCEPTION
            BEGIN
                ROLLBACK;
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31090, MESSAGE_TEXT='Business changes rolled back, but the audit record could not be saved.';
            END;
            START TRANSACTION;
            INSERT INTO RejectedOperation
               (DonationID,DatabaseLogin,SystemID,PersonID,ActionCode,ErrorNumber,Reason,BeforeData,RequestedData)
            VALUES (p_id,USER(),v_system,v_actor,COALESCE(p_action,''),v_error,v_message,v_before,
                JSON_OBJECT('hasPayload',p_payload IS NOT NULL));
            COMMIT;
        END;
        RESIGNAL;
    END;

    SET v_actor=final_person();
    SET v_system=(SELECT SystemID FROM SessionIdentity WHERE LoginName=SUBSTRING_INDEX(USER(),'@',1));
    IF v_actor IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001, MESSAGE_TEXT='This login has no active person assigned.';
    END IF;

    START TRANSACTION;
    IF p_id IS NOT NULL THEN
        SET v_state=NULL;
        SELECT d.DonationStatus,d.ReceivingLibraryID,d.DonorUserID,
               JSON_OBJECT('state',d.DonationStatus,'reason',d.DecisionNote)
        INTO v_state,v_library,v_donor,v_before
        FROM Donation d WHERE d.DonationID=p_id FOR UPDATE;
        IF v_state IS NULL OR (v_donor<>v_actor AND NOT EXISTS (
            SELECT 1 FROM DirectorLibrary dl JOIN UserRole ur ON ur.UserID=dl.UserID AND ur.RoleCode='DIRECTOR'
            WHERE dl.UserID=v_actor AND dl.LibraryID=v_library
        )) THEN
            SET v_before=NULL;
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001, MESSAGE_TEXT='This donation is unavailable to the current account.';
        END IF;
        SELECT DonationItemID,BookTitleID,OfferedQuantity,
               JSON_SET(v_before,'$.offered',OfferedQuantity,'$.accepted',AcceptedQuantity)
        INTO v_item,v_title,v_offered,v_before FROM DonationItem WHERE DonationID=p_id FOR UPDATE;
        IF v_item IS NULL THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31090, MESSAGE_TEXT='The donation has no item.';
        END IF;
    END IF;

    SELECT ToState,RoleCode,QuantityRule INTO v_next,v_role,v_rule
    FROM DonationTransition WHERE FromState=v_state AND ActionCode=p_action;
    IF v_next IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31003, MESSAGE_TEXT='This action is unavailable in the current state. Refresh the donation.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM UserRole WHERE UserID=v_actor AND RoleCode=v_role)
       OR (v_role='DIRECTOR' AND NOT EXISTS (SELECT 1 FROM DirectorLibrary WHERE UserID=v_actor AND LibraryID=v_library)) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31001, MESSAGE_TEXT='This login cannot perform the requested donation action.';
    END IF;

    IF p_payload IS NULL OR JSON_TYPE(p_payload)<>'OBJECT' OR EXISTS (
        SELECT 1 FROM JSON_TABLE(JSON_KEYS(p_payload),'$[*]' COLUMNS (FieldCode VARCHAR(255) PATH '$')) j
        WHERE NOT (p_id IS NULL AND j.FieldCode='_requestKey')
            AND NOT EXISTS (SELECT 1 FROM TransitionField f WHERE f.FromState=v_state AND f.ActionCode=p_action AND f.FieldCode=j.FieldCode)
    ) OR EXISTS (
        SELECT 1 FROM TransitionField f LEFT JOIN Indicator i USING (IndicatorCode)
        WHERE f.FromState=v_state AND f.ActionCode=p_action AND (
            (f.RequiredField AND COALESCE(JSON_TYPE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))),'NULL')='NULL')
            OR (JSON_CONTAINS_PATH(p_payload,'one',CONCAT('$.',f.FieldCode)) AND (
                (f.FieldType='integer' AND (JSON_TYPE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))) NOT IN ('INTEGER','UNSIGNED INTEGER')
                    OR (i.MinInteger IS NOT NULL AND CAST(JSON_UNQUOTE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))) AS DECIMAL(40,0))<i.MinInteger)
                    OR (i.MaxInteger IS NOT NULL AND CAST(JSON_UNQUOTE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))) AS DECIMAL(40,0))>i.MaxInteger)))
                OR (f.FieldType='text' AND (JSON_TYPE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode)))<>'STRING'
                    OR (i.MatchPattern IS NOT NULL AND NOT REGEXP_LIKE(JSON_UNQUOTE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))),i.MatchPattern))))
                OR (f.FieldType='select' AND (JSON_TYPE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode)))<>'STRING'
                    OR NOT EXISTS (SELECT 1 FROM IndicatorValue iv WHERE iv.IndicatorCode=f.IndicatorCode
                        AND BINARY iv.ValueCode=BINARY JSON_UNQUOTE(JSON_EXTRACT(p_payload,CONCAT('$.',f.FieldCode))))))
            ))
        )
    ) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='Check the required fields, valid choices, and quantity limits.';
    END IF;

    IF v_rule='OFFER' THEN
        IF JSON_CONTAINS_PATH(p_payload,'one','$._requestKey') THEN
            IF NOT REGEXP_LIKE(JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$._requestKey')),
                    '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$','c') THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='The submission request key is invalid.';
            END IF;
            SET v_request_key=JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$._requestKey'));
            SET v_request_sha=SHA2(CAST(JSON_ARRAY(p_action,JSON_REMOVE(p_payload,'$._requestKey')) AS CHAR),256);
            INSERT INTO DonationRequest (PersonID,RequestKey,PayloadSHA)
            VALUES (v_actor,v_request_key,v_request_sha) ON DUPLICATE KEY UPDATE RequestKey=RequestKey;
            SELECT PayloadSHA,DonationID INTO v_previous_sha,v_previous_id FROM DonationRequest
             WHERE PersonID=v_actor AND RequestKey=v_request_key FOR UPDATE;
            IF v_previous_sha<>v_request_sha THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31003, MESSAGE_TEXT='This request key belongs to a different offer.';
            END IF;
        END IF;
        SET v_library=JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.library'));
        SET v_title=JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.title'));
        SET v_offered=JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.quantity'));
    END IF;
    IF (v_rule='OFFER' AND (v_state<>'NEW' OR v_next<>'SUBMITTED'))
       OR (v_rule='ALL' AND v_next<>'ACCEPTED')
       OR (v_rule='BETWEEN' AND v_next<>'PARTIALLY_ACCEPTED')
       OR (v_rule='ZERO' AND v_next<>'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31090, MESSAGE_TEXT='The workflow metadata defines an inconsistent state transition.';
    END IF;
    IF v_previous_id IS NULL AND NOT EXISTS (SELECT 1 FROM Library WHERE LibraryID=v_library AND LibraryStatus='ACTIVE' FOR SHARE) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='Select an active receiving library.';
    END IF;

    IF v_previous_id IS NOT NULL THEN
        SET v_id=v_previous_id;
        SET v_next=(SELECT DonationStatus FROM Donation WHERE DonationID=v_id);
    ELSEIF v_rule='OFFER' THEN
        IF NOT EXISTS (SELECT 1 FROM BookTitle WHERE BookTitleID=v_title) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='Select an existing book title.';
        END IF;
        INSERT INTO Donation (DonorUserID,ReceivingLibraryID,DonationStatus) VALUES (v_actor,v_library,v_next);
        SET v_id=LAST_INSERT_ID();
        INSERT INTO DonationItem (DonationID,BookTitleID,OfferedQuantity) VALUES (v_id,v_title,v_offered);
        IF v_request_key IS NOT NULL THEN
            UPDATE DonationRequest SET DonationID=v_id WHERE PersonID=v_actor AND RequestKey=v_request_key;
        END IF;
    ELSE
        SET v_quantity=CASE v_rule WHEN 'ALL' THEN v_offered WHEN 'ZERO' THEN 0 ELSE JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.quantity')) END;
        IF v_rule='BETWEEN' AND (v_quantity IS NULL OR v_quantity < 1 OR v_quantity >= v_offered) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='Partial acceptance must be at least one copy and less than the number offered.';
        END IF;
        SET v_reason=JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.reason'));
        SET v_note=CONCAT(v_reason, IF(JSON_CONTAINS_PATH(p_payload,'one','$.note'),CONCAT(': ',JSON_UNQUOTE(JSON_EXTRACT(p_payload,'$.note'))),''));
        IF CHAR_LENGTH(v_note)>500 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31002, MESSAGE_TEXT='Shorten the decision details to fit the 500-character limit.';
        END IF;
        UPDATE DonationItem SET AcceptedQuantity=v_quantity WHERE DonationItemID=v_item;
        UPDATE Donation SET DonationStatus=v_next, DecidedAt=UTC_TIMESTAMP(6), DecidedByUserID=v_actor,
            DecisionNote=v_note WHERE DonationID=v_id;
        SET v_count=0;
        WHILE v_count<v_quantity DO
            INSERT INTO BookCopy (BookTitleID,CurrentLibraryID,CopyStatus,RegistrationSource,DonationItemID,RegisteredByUserID)
            VALUES (v_title,v_library,'AVAILABLE','DONATION',v_item,v_actor);
            SET v_count=v_count+1;
        END WHILE;
        INSERT INTO DonationReceipt (DonationID) VALUES (v_id);
    END IF;
    COMMIT;
    SELECT v_id AS DonationID,v_next AS DonationStatus;
END//

DELIMITER ;
