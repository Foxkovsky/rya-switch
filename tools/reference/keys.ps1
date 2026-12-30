Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$f=New-Object Windows.Forms.Form
$f.Text='Layout test - this window only'
$f.Size=New-Object Drawing.Size(600,380)
$f.StartPosition='CenterScreen'
$b=New-Object Windows.Forms.ListBox
$b.Dock='Fill'
$b.Font=New-Object Drawing.Font('Consolas',14)
$f.Controls.Add($b)
$f.KeyPreview=$true
$f.add_KeyDown({param($sender,$eventargs)
 if ($eventargs.KeyCode.ToString() -in @('Pause','Cancel','S','ShiftKey','Menu','ControlKey','LWin','RWin')) {
 $null=$b.Items.Add(('KeyDown  {0,-12} modifiers {1}' -f $eventargs.KeyCode,$eventargs.Modifiers))
 $eventargs.SuppressKeyPress=$true
 }
})
[void]$f.ShowDialog()
