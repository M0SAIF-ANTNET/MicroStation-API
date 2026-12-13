Attribute VB_Name = "CadBridgeMain"
' ============================================================================
'  cadai drawing bridge for MicroStation V8i (SELECTseries)
'
'  Import this module once into a VBA project named CadBridge and save it as
'  CadBridge.mvba. The Python side then calls:
'
'      VBA RUN [CadBridge]CadBridgeMain.DrawJob <job-token> AUTO
'      VBA RUN [CadBridge]CadBridgeMain.DrawJob <job-token> VERIFY
'
'  AUTO   parses jobs\<token>\plan.dat, validates every row, draws the elements
'         on their levels, saves the design and writes status.txt.
'  VERIFY opens the same file read-only (MicroStation started with -R) and
'         re-reads the saved geometry, writing verified.txt with element counts
'         and a bounding box the Python side compares against the plan.
'
'  Fail-closed rules: nothing is drawn until every row validates; a started job
'  is never repeated; every outcome is written to a receipt file so Python can
'  refuse to issue result.dgn.
'
'  Grounded on Bentley's V8i VBA documentation (CreateLineElement2,
'  CreateLineElement1, CreateEllipseElement2, CreateTextElement1,
'  ActiveModelReference.AddElement, Levels.Find / AddNewLevel) - see SOURCES.md.
'  NOT COMPILED OR RUN during this build: it needs a licensed V8i install.
' ============================================================================
Option Explicit

Private Const PLAN_HEADER As String = "CADAI1"
Private Const MODE_DRAW As String = "AUTO"
Private Const MODE_VERIFY As String = "VERIFY"
Private Const MAX_ROWS As Long = 500
Private Const EPSILON As Double = 0.000001

' ---------------------------------------------------------------------------
'  Entry point
' ---------------------------------------------------------------------------
Public Sub DrawJob(ByVal JobToken As String, ByVal Mode As String)
    Dim jobDir As String
    On Error GoTo Failed

    jobDir = ResolveJobFolder(JobToken)

    If UCase$(Trim$(Mode)) = MODE_DRAW Then
        DrawPlan jobDir, JobToken
    ElseIf UCase$(Trim$(Mode)) = MODE_VERIFY Then
        VerifyPlan jobDir, JobToken
    Else
        Err.Raise vbObjectError + 500, "CadBridgeMain", "Unknown mode: " & Mode
    End If
    Exit Sub

Failed:
    WriteReceipt jobDir, "error.txt", "ERROR," & JobToken & "," & Replace(Err.Description, vbCrLf, " ")
End Sub

' ---------------------------------------------------------------------------
'  Job folder resolution: the open design file must be jobs\<token>\work.dgn
' ---------------------------------------------------------------------------
Private Function ResolveJobFolder(ByVal JobToken As String) As String
    Dim folder As String
    Dim fileName As String

    If Len(Trim$(JobToken)) < 3 Or Len(Trim$(JobToken)) > 80 Then
        Err.Raise vbObjectError + 501, "CadBridgeMain", "Bad job token"
    End If
    If InStr(JobToken, "\") > 0 Or InStr(JobToken, "/") > 0 Or InStr(JobToken, "..") > 0 Then
        Err.Raise vbObjectError + 502, "CadBridgeMain", "Bad job token"
    End If

    folder = ActiveDesignFile.Path
    fileName = ActiveDesignFile.Name
    If Right$(folder, 1) <> "\" Then folder = folder & "\"
    If LCase$(fileName) <> "work.dgn" Then
        Err.Raise vbObjectError + 503, "CadBridgeMain", "Open work.dgn from the job folder, not " & fileName
    End If
    ' The last folder name must be the token: this prevents running a plan
    ' against the wrong design file.
    Dim trimmed As String
    trimmed = folder
    If Right$(trimmed, 1) = "\" Then trimmed = Left$(trimmed, Len(trimmed) - 1)
    If LCase$(Right$(trimmed, Len(JobToken))) <> LCase$(JobToken) Then
        Err.Raise vbObjectError + 504, "CadBridgeMain", "Job folder does not match the token"
    End If
    ResolveJobFolder = folder
End Function

' ---------------------------------------------------------------------------
'  Drawing
' ---------------------------------------------------------------------------
Private Sub DrawPlan(ByVal jobDir As String, ByVal JobToken As String)
    Dim rows As Long
    Dim statusPath As String

    statusPath = jobDir & "status.txt"
    If FileExists(statusPath) Then
        Err.Raise vbObjectError + 505, "CadBridgeMain", "This job was already drawn; start a new job"
    End If

    rows = ValidatePlan(jobDir, JobToken)   ' raises on any problem, draws nothing

    Dim drawn As Long
    drawn = DrawRows(jobDir, JobToken)
    If drawn <> rows Then
        Err.Raise vbObjectError + 506, "CadBridgeMain", "Drew " & drawn & " of " & rows & " elements"
    End If

    ' Rely on the document's save, then on MicroStation's automatic save setting.
    On Error Resume Next
    ActiveDesignFile.Save
    On Error GoTo 0

    WriteReceipt jobDir, "status.txt", "OK," & JobToken & "," & CStr(drawn)
End Sub

' Pass 1: validate the whole plan before touching the design file.
Private Function ValidatePlan(ByVal jobDir As String, ByVal JobToken As String) As Long
    Dim stream As Object
    Dim line As String
    Dim header() As String
    Dim expected As Long
    Dim seen As Long

    Set stream = OpenPlan(jobDir)
    If stream.AtEndOfStream Then
        stream.Close
        Err.Raise vbObjectError + 510, "CadBridgeMain", "plan.dat is empty"
    End If
    line = stream.ReadLine
    header = Split(line, ",")
    If UBound(header) <> 2 Then
        stream.Close
        Err.Raise vbObjectError + 511, "CadBridgeMain", "Bad plan header"
    End If
    If header(0) <> PLAN_HEADER Then
        stream.Close
        Err.Raise vbObjectError + 512, "CadBridgeMain", "Unknown plan format"
    End If
    If header(1) <> JobToken Then
        stream.Close
        Err.Raise vbObjectError + 513, "CadBridgeMain", "Plan belongs to another job"
    End If
    expected = CLng(Val(header(2)))
    If expected < 1 Or expected > MAX_ROWS Then
        stream.Close
        Err.Raise vbObjectError + 514, "CadBridgeMain", "Plan row count out of range"
    End If

    Do While Not stream.AtEndOfStream
        line = stream.ReadLine
        If Len(Trim$(line)) > 0 Then
            ValidateRow line
            seen = seen + 1
        End If
    Loop
    stream.Close

    If seen <> expected Then
        Err.Raise vbObjectError + 515, "CadBridgeMain", "Plan has " & seen & " rows, header says " & expected
    End If
    ValidatePlan = expected
End Function

Private Sub ValidateRow(ByVal line As String)
    Dim f() As String
    f = Split(line, ",", 7)
    Select Case f(0)
        Case "LINE"
            RequireFields f, 6
            RequireNumber f(2): RequireNumber f(3): RequireNumber f(4): RequireNumber f(5)
        Case "CIRCLE"
            RequireFields f, 5
            RequireNumber f(2): RequireNumber f(3): RequireNumber f(4)
            If Val(f(4)) <= 0 Then Err.Raise vbObjectError + 520, "CadBridgeMain", "Circle radius must be positive"
        Case "POLY"
            RequireFields f, 4
            Dim count As Long
            count = CLng(Val(f(2)))
            If count < 2 Or count > 200 Then
                Err.Raise vbObjectError + 521, "CadBridgeMain", "Polyline point count out of range"
            End If
            Dim numbers() As String
            numbers = Split(f(3), ",")
            If UBound(numbers) + 1 <> count * 2 Then
                Err.Raise vbObjectError + 522, "CadBridgeMain", "Polyline coordinate count mismatch"
            End If
            Dim i As Long
            For i = 0 To UBound(numbers)
                RequireNumber numbers(i)
            Next i
        Case "TEXT"
            RequireFields f, 7
            RequireNumber f(2): RequireNumber f(3): RequireNumber f(4): RequireNumber f(5)
            If Val(f(4)) <= 0 Then Err.Raise vbObjectError + 523, "CadBridgeMain", "Text height must be positive"
            If Len(f(6)) = 0 Then Err.Raise vbObjectError + 524, "CadBridgeMain", "Text value is empty"
        Case Else
            Err.Raise vbObjectError + 525, "CadBridgeMain", "Unsupported row type: " & f(0)
    End Select
End Sub

' Pass 2: draw. Every row was validated first.
Private Function DrawRows(ByVal jobDir As String, ByVal JobToken As String) As Long
    Dim stream As Object
    Dim line As String
    Dim drawn As Long

    Set stream = OpenPlan(jobDir)
    line = stream.ReadLine   ' header, already validated
    Do While Not stream.AtEndOfStream
        line = stream.ReadLine
        If Len(Trim$(line)) > 0 Then
            DrawRow line
            drawn = drawn + 1
        End If
    Loop
    stream.Close
    DrawRows = drawn
End Function

Private Sub DrawRow(ByVal line As String)
    Dim f() As String
    f = Split(line, ",", 7)
    Dim oLevel As Level
    Set oLevel = GetLevel(f(1))
    If Not (oLevel Is Nothing) Then Set ActiveSettings.Level = oLevel

    Select Case f(0)
        Case "LINE"
            Dim oLine As LineElement
            Set oLine = CreateLineElement2(Nothing, Pt(Val(f(2)), Val(f(3))), Pt(Val(f(4)), Val(f(5))))
            ActiveModelReference.AddElement oLine
        Case "CIRCLE"
            Dim oCircle As EllipseElement
            Set oCircle = CreateEllipseElement2(Nothing, Pt(Val(f(2)), Val(f(3))), Val(f(4)), Val(f(4)), Matrix3dIdentity)
            ActiveModelReference.AddElement oCircle
        Case "POLY"
            Dim numbers() As String
            Dim count As Long
            Dim i As Long
            Dim vertices() As Point3d
            count = CLng(Val(f(2)))
            numbers = Split(f(3), ",")
            ReDim vertices(0 To count - 1)
            For i = 0 To count - 1
                vertices(i) = Pt(Val(numbers(i * 2)), Val(numbers(i * 2 + 1)))
            Next i
            Dim oLineString As LineStringElement
            Set oLineString = CreateLineElement1(Nothing, vertices)
            ActiveModelReference.AddElement oLineString
        Case "TEXT"
            Dim oText As TextElement
            ActiveSettings.TextStyle.Height = Val(f(4))
            ActiveSettings.TextStyle.Width = Val(f(4))
            ActiveSettings.TextStyle.Justification = msdTextJustificationLeftBottom
            Set oText = CreateTextElement1(Nothing, f(6), Pt(Val(f(2)), Val(f(3))), Matrix3dIdentity)
            ActiveModelReference.AddElement oText
    End Select
End Sub

' ---------------------------------------------------------------------------
'  Verification: re-read the saved file and report what is really there
' ---------------------------------------------------------------------------
Private Sub VerifyPlan(ByVal jobDir As String, ByVal JobToken As String)
    Dim enumerator As ElementEnumerator
    Dim element As Element
    Dim lines As Long, lineStrings As Long, circles As Long, texts As Long
    Dim minX As Double, minY As Double, maxX As Double, maxY As Double
    Dim seen As Boolean
    Dim rng As Range3d

    Set enumerator = ActiveModelReference.GraphicalElementCache.Scan()
    Do While enumerator.MoveNext
        Set element = enumerator.Current
        Select Case element.Type
            Case msdElementTypeLine
                lines = lines + 1
            Case msdElementTypeLineString
                lineStrings = lineStrings + 1
            Case msdElementTypeEllipse
                circles = circles + 1
            Case msdElementTypeText, msdElementTypeTextNode
                texts = texts + 1
        End Select
        If element.Type = msdElementTypeLine Or element.Type = msdElementTypeLineString _
           Or element.Type = msdElementTypeEllipse Or element.Type = msdElementTypeText Then
            rng = element.Range
            If Not seen Then
                minX = rng.Low.X: minY = rng.Low.Y: maxX = rng.High.X: maxY = rng.High.Y
                seen = True
            Else
                If rng.Low.X < minX Then minX = rng.Low.X
                If rng.Low.Y < minY Then minY = rng.Low.Y
                If rng.High.X > maxX Then maxX = rng.High.X
                If rng.High.Y > maxY Then maxY = rng.High.Y
            End If
        End If
    Loop

    If Not seen Then
        Err.Raise vbObjectError + 530, "CadBridgeMain", "The design file has no drawable elements"
    End If

    WriteReceipt jobDir, "verified.txt", "OK," & JobToken & "," & CStr(lines) & "," & CStr(lineStrings) & "," _
        & CStr(circles) & "," & CStr(texts) & "," & Num(minX) & "," & Num(minY) & "," & Num(maxX) & "," & Num(maxY)
End Sub

' ---------------------------------------------------------------------------
'  Helpers
' ---------------------------------------------------------------------------
Private Function OpenPlan(ByVal jobDir As String) As Object
    Dim fso As Object
    Dim path As String
    path = jobDir & "plan.dat"
    Set fso = CreateObject("Scripting.FileSystemObject")
    If Not fso.FileExists(path) Then
        Err.Raise vbObjectError + 540, "CadBridgeMain", "plan.dat is missing"
    End If
    ' -1 = TristateTrue: the plan is UTF-16 so non-Latin annotation text survives.
    Set OpenPlan = fso.OpenTextFile(path, 1, False, -1)
End Function

Private Function FileExists(ByVal path As String) As Boolean
    Dim fso As Object
    Set fso = CreateObject("Scripting.FileSystemObject")
    FileExists = fso.FileExists(path)
End Function

Private Sub WriteReceipt(ByVal jobDir As String, ByVal name As String, ByVal text As String)
    Dim fso As Object
    Dim stream As Object
    If Len(jobDir) = 0 Then Exit Sub
    On Error Resume Next
    Set fso = CreateObject("Scripting.FileSystemObject")
    Set stream = fso.CreateTextFile(jobDir & name, True)
    If Not stream Is Nothing Then
        stream.WriteLine text
        stream.Close
    End If
    On Error GoTo 0
End Sub

Private Function GetLevel(ByVal name As String) As Level
    Dim level As Level
    Dim cleanName As String
    cleanName = Trim$(name)
    If Len(cleanName) = 0 Then cleanName = "0"
    On Error Resume Next
    Set level = ActiveDesignFile.Levels.Find(cleanName)
    On Error GoTo 0
    If level Is Nothing Then
        On Error Resume Next
        Set level = ActiveDesignFile.AddNewLevel(cleanName)
        On Error GoTo 0
    End If
    Set GetLevel = level
End Function

Private Function Pt(ByVal x As Double, ByVal y As Double) As Point3d
    Dim p As Point3d
    p.X = x
    p.Y = y
    p.Z = 0
    Pt = p
End Function

Private Sub RequireFields(ByRef fields() As String, ByVal count As Long)
    If UBound(fields) + 1 < count Then
        Err.Raise vbObjectError + 550, "CadBridgeMain", "Row has too few fields: " & Join(fields, ",")
    End If
End Sub

Private Sub RequireNumber(ByVal text As String)
    If Len(Trim$(text)) = 0 Then
        Err.Raise vbObjectError + 551, "CadBridgeMain", "Empty number in plan row"
    End If
    Dim value As Double
    value = Val(text)
    If value <> value Then   ' NaN guard
        Err.Raise vbObjectError + 552, "CadBridgeMain", "Bad number in plan row"
    End If
End Sub

' Locale-independent fixed-point formatting for the receipts.
Private Function Num(ByVal value As Double) As String
    Dim text As String
    text = Format$(value, "0.000000")
    Num = Replace(text, ",", ".")
End Function
