using System;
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
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string share = @"\\localhost\" + local[0] + "$" + local.Substring(2);
        if (!Directory.Exists(share))
        {
            if (!quiet) MessageBox.Show(NotAdmin, "Arcas");
            return 1;
        }
        string folder = Path.Combine(local, "Arcas", "addin");
        Directory.CreateDirectory(folder);
        File.Copy(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "addin", "arcas.xml"), Path.Combine(folder, "arcas.xml"), true);
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Key))
        {
            k.SetValue("Id", Catalog);
            k.SetValue("Url", Path.Combine(share, "Arcas", "addin"));
            k.SetValue("Flags", 1, RegistryValueKind.DWord);
        }
        if (!quiet) MessageBox.Show("Arcas is ready. Open Excel, then click Home > Add-ins > More Add-ins > SHARED FOLDER > Arcas > Add.", "Arcas");
        return 0;
    }
}
