using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using Microsoft.Win32;

static class Arcas
{
    const string Catalog = "{7c2e5b90-41a8-4d6f-9b3e-0a8d6f1c2e47}";
    const string Key = @"Software\Microsoft\Office\16.0\WEF\TrustedCatalogs\" + Catalog;
    const string NotAdmin = "Arcas could not finish. Your Windows account is not an administrator on this PC. Ask the person who looks after your computers to install it for you.";

    static int Main(string[] args)
    {
        bool quiet = args.Length > 0 && args[0] == "quiet";
        string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Arcas", "addin");
        Directory.CreateDirectory(folder);
        File.Copy(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "addin", "arcas.xml"), Path.Combine(folder, "arcas.xml"), true);
        string share = @"\\localhost\" + folder[0] + "$" + folder.Substring(2);
        if (!File.Exists(Path.Combine(share, "arcas.xml")))
        {
            if (!quiet) MessageBox.Show(NotAdmin, "Arcas");
            return 1;
        }
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Key))
        {
            k.SetValue("Id", Catalog);
            k.SetValue("Url", share);
            k.SetValue("Flags", 1, RegistryValueKind.DWord);
        }
        if (quiet) return 0;
        string excel = "Desktop Excel was not found. Once it is installed, open Arcas again.";
        try
        {
            Process.Start(new ProcessStartInfo("excel.exe") { UseShellExecute = true });
            excel = "Excel is opening.";
        }
        catch (Win32Exception) { }
        MessageBox.Show("Arcas is ready. " + excel + "\n\nIn Excel: Home > Add-ins > More Add-ins > SHARED FOLDER > Arcas > Add.", "Arcas");
        return 0;
    }
}
